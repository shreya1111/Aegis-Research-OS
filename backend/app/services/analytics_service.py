"""Analytics service for Phase 8 - data profiling and AI-assisted analysis."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID

import pandas as pd

from app.core.config import get_settings
from app.core.errors import ValidationError
from app.core.llm.provider import LLMProvider, Message
from app.db.repositories.analytics_repository import AnalyticsRepository

logger = logging.getLogger(__name__)


def _json_safe(value: Any) -> Any:
    """`value` with every NaN or infinity replaced by `None`.

    Python's `json` happily writes `NaN`, but PostgreSQL's JSONB rejects it, so one empty
    column (a mean of nothing) used to make the whole save fail.
    """
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_safe(item) for item in value]
    return value


class DatasetRejectedError(ValueError):
    """The file is not a usable dataset; the message is safe to show to the user."""


def _numeric_stat(series: pd.Series[Any], statistic: str) -> float | None:
    """Return one summary statistic of ``series``, or None when it is NaN."""
    value = getattr(series, statistic)()
    return None if pd.isna(value) else float(value)


class AnalyticsService:
    """Service for analytics operations: profiling, analysis, charting."""

    def __init__(
        self,
        *,
        repository: AnalyticsRepository,
        llm_provider: LLMProvider,
    ) -> None:
        self._repo = repository
        self._llm = llm_provider

    async def profile_dataset(
        self,
        dataset_id: UUID,
        csv_content: bytes,
    ) -> dict[str, Any]:
        """Profile a CSV dataset: detect types, generate summary statistics."""
        try:
            try:
                df = pd.read_csv(io.BytesIO(csv_content))
            except UnicodeDecodeError:
                raise DatasetRejectedError("The file is not a UTF-8 text CSV.") from None
            except (pd.errors.EmptyDataError, pd.errors.ParserError) as error:
                raise DatasetRejectedError("The file could not be read as a CSV.") from error
            if df.empty:
                raise DatasetRejectedError("The CSV has a header but no data rows.")

            # Basic info
            row_count, column_count = df.shape

            # Generate profile data
            profile = {
                "columns": {},
                "summary": {
                    "row_count": row_count,
                    "column_count": column_count,
                    "columns": list(df.columns),
                },
            }

            # Profile each column
            for col in df.columns:
                col_data = df[col]
                col_profile = {
                    "dtype": str(col_data.dtype),
                    "null_count": int(col_data.isnull().sum()),
                    "null_percentage": float(col_data.isnull().sum() / len(col_data) * 100),
                    "unique_count": int(col_data.nunique()),
                }

                # Add type-specific stats
                if pd.api.types.is_numeric_dtype(col_data):
                    col_profile.update(
                        {
                            statistic: _numeric_stat(col_data, statistic)
                            for statistic in ("min", "max", "mean", "median", "std")
                        }
                    )
                elif pd.api.types.is_object_dtype(col_data) or pd.api.types.is_string_dtype(
                    col_data
                ):
                    # String/categorical stats
                    top_values = col_data.value_counts().head(10).to_dict()
                    col_profile["top_values"] = {str(k): int(v) for k, v in top_values.items()}

                profile["columns"][col] = col_profile

            # Update repository
            await self._repo.update_dataset_profile(
                dataset_id,
                row_count=row_count,
                column_count=column_count,
                profile_data=_json_safe(profile),
            )

            return profile

        except Exception as exc:
            logger.error(f"Failed to profile dataset {dataset_id}: {exc}")
            # A failed save leaves the session unusable until it is rolled back; without
            # this the dataset was never marked failed and stayed `pending` forever.
            await self._repo.rollback()
            reason = (
                str(exc)
                if isinstance(exc, DatasetRejectedError)
                else "The file could not be profiled."
            )
            await self._repo.mark_dataset_failed(dataset_id, reason)
            raise ValidationError("Failed to profile CSV.") from exc

    async def analyze_dataset(
        self,
        analysis_id: UUID,
        dataset_id: UUID,
        question: str,
        csv_content: bytes,
        profile_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Generate AI-assisted analysis of the dataset."""
        try:
            # Generate analysis code using LLM
            analysis_code = await self._generate_analysis_code(
                question=question,
                profile_data=profile_data,
            )

            # Execute the code in a sandboxed environment
            result_data, chart_data = await self._execute_analysis_code(
                code=analysis_code,
                csv_content=csv_content,
            )

            # Generate plain-language explanation
            explanation = await self._generate_explanation(
                question=question,
                analysis_code=analysis_code,
                result_data=result_data,
            )

            # Update repository
            await self._repo.update_analysis_result(
                analysis_id,
                analysis_code=analysis_code,
                result_data=_json_safe(result_data),
                chart_data=_json_safe(chart_data),
                explanation=explanation,
            )

            return {
                "analysis_code": analysis_code,
                "result_data": result_data,
                "chart_data": chart_data,
                "explanation": explanation,
            }

        except Exception as exc:
            logger.error(f"Failed to analyze dataset: {exc}")
            await self._repo.rollback()
            # ValidationError messages are already written for the user; anything else is not.
            reason = (
                exc.message
                if isinstance(exc, ValidationError)
                else "The analysis could not be completed."
            )
            await self._repo.mark_analysis_failed(analysis_id, reason)
            raise ValidationError("Analysis failed.") from exc

    async def _generate_analysis_code(
        self,
        question: str,
        profile_data: dict[str, Any],
    ) -> str:
        """Use LLM to generate pandas analysis code."""
        system_prompt = (
            "You are a data analysis assistant. Generate Python code using pandas "
            "to answer the user's question about their dataset.\n\n"
            "Rules:\n"
            "1. The CSV data is available as a pandas DataFrame named 'df'\n"
            "2. Output ONLY valid Python code, no explanations\n"
            "3. Use matplotlib or seaborn for visualizations if needed\n"
            "4. Store results in a dictionary named 'result'\n"
            "5. Store chart data (if any) in a dictionary named 'chart' with keys: "
            "type, data, layout\n"
            "6. Do NOT use plt.show(), save figures to 'chart' instead\n"
            "7. Keep code safe: no file system access, no network calls, no subprocess\n"
            "8. Code must be self-contained and executable\n\n"
            "Dataset profile:\n" + json.dumps(profile_data, indent=2)
        )

        messages = [
            Message(role="system", content=system_prompt),
            Message(role="user", content=f"Question: {question}"),
        ]

        response = await self._llm.complete(
            messages=messages,
            model_tier="strong",
            max_tokens=2000,
        )

        # Extract code from response (remove markdown if present)
        code = response.text.strip()
        if code.startswith("```python"):
            code = code[9:]
        if code.startswith("```"):
            code = code[3:]
        if code.endswith("```"):
            code = code[:-3]

        return code.strip()

    async def _execute_analysis_code(
        self,
        code: str,
        csv_content: bytes,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Execute generated analysis code in a constrained child process.

        Containment is layered (design FR-H4): static rejection of host-access
        constructs, an isolated interpreter (``-I``) started in a scratch
        directory holding only the dataset, a minimum environment, a wall-clock
        timeout, and — on POSIX — CPU, address-space, file-size and process
        limits. The static check is defence in depth rather than the security
        boundary; the process limits contain anything it misses.
        """
        self._validate_code_safety(code)

        if not self._resource_limits_supported():
            # The CPU, memory and file-size caps only exist on POSIX. Fail closed
            # in production; allow local development on Windows with a warning.
            if get_settings().is_production:
                logger.error(
                    "analytics.sandbox_unavailable",
                    extra={"event": "analytics.sandbox_unavailable", "os_name": os.name},
                )
                raise ValidationError("Analysis code cannot be run safely on this host.")
            logger.warning(
                "analytics.sandbox_limits_unavailable",
                extra={"event": "analytics.sandbox_limits_unavailable", "os_name": os.name},
            )

        with tempfile.TemporaryDirectory(prefix="aegis-analysis-") as work_dir:
            work_path = Path(work_dir)
            (work_path / "data.csv").write_bytes(csv_content)
            (work_path / "mpl").mkdir()

            execution_code = (
                self._child_limits_preamble()
                + """
import pandas as pd
import numpy as np
import json

# The dataset is the only file in the child's working directory.
df = pd.read_csv('data.csv')

result = {}
chart = None

"""
                + code
                + """

print(json.dumps({'result': result, 'chart': chart}, default=str))
"""
            )
            try:
                # The child is a blocking process; run it in a worker thread so a
                # slow analysis cannot stall the event loop for every request.
                proc = await asyncio.to_thread(
                    subprocess.run,
                    [sys.executable, "-I", "-c", execution_code],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    cwd=work_dir,
                    stdin=subprocess.DEVNULL,
                    env=self._sandbox_environment(work_path),
                    check=False,
                )
            except subprocess.TimeoutExpired:
                logger.warning(
                    "analytics.analysis_code_timeout",
                    extra={"event": "analytics.analysis_code_timeout"},
                )
                raise ValidationError("The generated analysis took too long to run.") from None

        if proc.returncode != 0:
            # Child stderr may contain paths or dataset fragments; record it
            # server-side and return a non-revealing message (design §9.5).
            logger.warning(
                "analytics.analysis_code_failed",
                extra={
                    "event": "analytics.analysis_code_failed",
                    "returncode": proc.returncode,
                    "stderr_tail": proc.stderr[-500:] if proc.stderr else "",
                },
            )
            raise ValidationError("The generated analysis could not be executed.")

        try:
            output = json.loads(proc.stdout.strip())
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValidationError(
                "The generated analysis did not return a readable result."
            ) from exc

        return output.get("result", {}), output.get("chart")

    @staticmethod
    def _sandbox_environment(work_path: Path) -> dict[str, str]:
        """A minimum environment: no secrets, no Python paths, scratch HOME."""
        allowed = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "LANG", "LC_ALL")
        env = {key: os.environ[key] for key in allowed if key in os.environ}
        env.update(
            {
                "HOME": str(work_path),
                "TMPDIR": str(work_path),
                "TEMP": str(work_path),
                "TMP": str(work_path),
                "MPLCONFIGDIR": str(work_path / "mpl"),
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        return env

    @staticmethod
    def _resource_limits_supported() -> bool:
        """Whether this host can apply the child-process resource caps."""
        return os.name == "posix"

    @staticmethod
    def _child_limits_preamble() -> str:
        """POSIX resource caps, applied inside the child before pandas loads.

        Applied in the child rather than through ``preexec_fn``: the runner uses
        a worker thread to avoid blocking the event loop, and fork-time hooks
        are unsafe in a multi-threaded process.

        ``RLIMIT_NPROC`` is deliberately not lowered — Linux enforces it per
        UID, so any value below the host's current process count would break
        thread creation inside numpy/BLAS and fail every analysis.
        """
        if os.name != "posix":
            return ""
        return (
            "import resource\n"
            "for _limit, _value in (\n"
            "    (resource.RLIMIT_CPU, 30),\n"
            "    (resource.RLIMIT_AS, 1 << 30),\n"
            "    (resource.RLIMIT_FSIZE, 16 << 20),\n"
            "):\n"
            "    resource.setrlimit(_limit, (_value, _value))\n"
        )

    #: Modules generated code may import. Everything else is host access, not
    #: analysis: pandas/numpy are preloaded, so imports are rarely needed.
    _ALLOWED_IMPORT_ROOTS = frozenset(
        {"pandas", "numpy", "matplotlib", "seaborn", "json", "math", "statistics", "datetime"}
    )

    _FORBIDDEN_CODE_PATTERNS: tuple[tuple[str, str], ...] = (
        (r"__", "dunder access"),
        (
            r"\b(?:eval|exec|compile|getattr|setattr|delattr|globals|locals|vars|input|breakpoint|open)\s*\(",
            "dynamic execution or file access",
        ),
        (
            r"\b(?:os|sys|subprocess|socket|requests|urllib|http|ftplib|smtplib|ctypes|"
            r"importlib|pickle|shutil|pathlib|glob|tempfile|builtins|multiprocessing)\b",
            "host or network access",
        ),
        (
            r"\.(?:read_[a-z_]+|to_(?:csv|pickle|excel|sql|parquet|html|xml|clipboard))\s*\(",
            "file access",
        ),
        (r"\bwhile\s+(?:True|1)\s*:", "unbounded loop"),
    )

    def _validate_code_safety(self, code: str) -> None:
        """Reject code that reaches outside the analysis sandbox (design FR-H4)."""
        for pattern, reason in self._FORBIDDEN_CODE_PATTERNS:
            if re.search(pattern, code, re.IGNORECASE):
                logger.warning(
                    "analytics.analysis_code_rejected",
                    extra={"event": "analytics.analysis_code_rejected", "reason": reason},
                )
                raise ValidationError(
                    "The generated analysis code contains a disallowed operation."
                )

        for line in code.splitlines():
            stripped = line.strip()
            modules: list[str] = []
            if stripped.startswith("import "):
                modules = [part.split(" as ")[0].strip() for part in stripped[7:].split(",")]
            elif stripped.startswith("from "):
                modules = [stripped[5:].split(" import ")[0].strip()]

            for module in modules:
                if module.split(".")[0] not in self._ALLOWED_IMPORT_ROOTS:
                    raise ValidationError(
                        "The generated analysis code imports a disallowed module."
                    )

    async def _generate_explanation(
        self,
        question: str,
        analysis_code: str,
        result_data: dict[str, Any],
    ) -> str:
        """Generate plain-language explanation of the analysis."""
        system_prompt = (
            "You are a data analysis assistant. Explain the analysis results in "
            "plain language that non-technical users can understand.\n\n"
            "Focus on:\n"
            "1. What was analyzed\n"
            "2. Key findings\n"
            "3. What the numbers mean\n"
            "4. Any notable patterns or insights\n\n"
            "Be concise but informative."
        )

        user_content = f"""Question: {question}

Analysis performed:
{analysis_code}

Results:
{json.dumps(result_data, indent=2)}

Provide a clear, plain-language explanation of these results."""

        messages = [
            Message(role="system", content=system_prompt),
            Message(role="user", content=user_content),
        ]

        response = await self._llm.complete(
            messages=messages,
            model_tier="fast",
            max_tokens=1000,
        )

        return response.text.strip()
