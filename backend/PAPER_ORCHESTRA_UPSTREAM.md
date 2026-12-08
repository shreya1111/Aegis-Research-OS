# PaperOrchestra Upstream Integration Manifest

## Repository Information
- **Repository**: https://github.com/google-research/paper-orchestra
- **Pinned Commit**: `d9bae997e793a015ed38bb1605be9eb58c00284f`
- **Commit Date**: Latest as of November 30, 2024
- **Commit Message**: "Merge pull request #4 from obrienciaran/fix/invalid-escape-sequences"
- **License**: Apache License 2.0
- **Copyright**: Copyright 2026 Google LLC

## License Compliance
The PaperOrchestra project is licensed under Apache License 2.0, which allows:
- Commercial use
- Modification
- Distribution
- Patent use
- Private use

Requirements:
- Include copy of license
- State changes made
- Include copyright notice
- Include NOTICE file if present

## Integration Approach
We integrate PaperOrchestra as an isolated subprocess execution via CLI, not as a library dependency. This maintains clear boundaries and simplifies upgrades.

## CLI Interface (Verified)
```bash
python paper_writing_cli.py \
  --raw_materials_dir <path> \
  --latex_template_dir <path> \
  --output_dir <path> \
  --idea_filename "idea_sparse.md" \
  --experimental_log_filename "experimental_log.md" \
  --writer_model_name "gemini-3.1-pro-preview" \
  --reflection_model_name "gemini-3.1-pro-preview" \
  --research_cutoff "2024-11" \
  --use_plotting false \
  --plotting_model_name "gemini-3.1-pro-preview" \
  --image_model_name "gemini-3-pro-image-preview" \
  --plotting_max_critic_rounds 3
```

## Input Structure
Raw materials directory must contain:
```
raw_materials/
  ├── idea_sparse.md           (required)
  ├── experimental_log.md      (required)
  └── figures/                 (optional, required if use_plotting=false)
      ├── figure1.pdf
      ├── figure2.png
      └── ...
```

## Output Structure (read from source at the pinned commit)
Derived from `methods/paper_writer.py` and `methods/agents/content_refinement_agent.py`.
Not yet observed from a real run (that needs a live LLM key).
```
output_dir/
  ├── raw_materials/                           (copy of the input)
  ├── outline.json
  ├── literature_agent_output/                 (outline_v1.json, updated_template.tex,
  │                                             references.bib, citation_map.json)
  ├── latex_writeup/                           (template copy; raw_draft_paper.tex,
  │                                             references.bib, figures/)
  ├── content_refinement_workdir/
  │     └── final_refined_paper.tex            (final LaTeX source)
  └── final_paper.pdf                          (compiled PDF; the only file the CLI asserts on)
```
Aegis reads the PDF from `final_paper.pdf`, the LaTeX from
`content_refinement_workdir/final_refined_paper.tex` (falling back to
`latex_writeup/raw_draft_paper.tex`), and the bibliography from
`latex_writeup/references.bib`. See `locate_outputs` in
`app/services/paper_studio/adapter.py`. A run with no `final_paper.pdf` is treated as failed.

## Runtime requirements (verified in source)
- The CLI shells out to `pdflatex` and `bibtex` (`utils/pdf_utils.py::compile_latex`), so a
  TeX Live install is required in the worker image.
- Templates live in `templates/` (`cvpr2025`, `iclr2025`). The earlier draft of this document
  and the first config default said `latex_templates/`, which does not exist.
- The CLI imports `methods` and `utils` relative to its own directory, so it must run with the
  repository root as the working directory (the adapter does this).
- Credentials are read from the environment: `GEMINI_API_KEY`, `OPENAI_API_KEY`,
  `VERTEX_AI_PROJECT`/`VERTEX_AI_LOCATION`, and optionally `SEMANTIC_SCHOLAR_API_KEY`.

## Supported Models (from CLI)
### Writer and Literature Agents
- gemini-3.1-pro-preview (default)
- OpenAI models (via OPENAI_API_KEY)
- Vertex AI models (via VERTEX_AI_PROJECT, VERTEX_AI_LOCATION)

### Reflection Agents
- Same as writer models

### Plotting Agent (when enabled)
- gemini-3.1-pro-preview (default)
- Requires vision model: gemini-3-pro-image-preview

## Supported Templates
Verified templates in `templates/` directory:
- cvpr2025
- iclr2025

## Dependencies (from requirements.txt)
Core dependencies:
- google-genai
- joblib
- json_repair
- matplotlib (for plotting agent)
- numpy
- openai
- opencv-python
- pydantic
- PyMuPDF, pymupdf4llm (PDF handling)
- pyOpenSSL
- pypdf
- python-dotenv
- requests
- rich (terminal formatting)
- streamlit (demo UI, not needed for CLI)
- thefuzz (fuzzy matching)
- tqdm (progress bars)

## Security Considerations
1. **Command Execution**: Use subprocess with argument list, never shell=True
2. **Path Validation**: All input/output paths must be validated and canonical
3. **Model Allowlist**: Restrict models to approved list
4. **Template Allowlist**: Restrict templates to verified list
5. **Timeout**: Enforce maximum execution time (suggested: 30 minutes)
6. **Resource Limits**: CPU, memory, disk usage limits where possible
7. **Credential Isolation**: API keys passed via environment, never command line
8. **Output Validation**: Verify expected artifacts exist and are valid

## Known Behavior
1. CLI may return exit code 0 even on failure - must check for artifact existence
2. Requires write access to output directory
3. Copies raw materials to output directory
4. Generates timestamped output directory if not specified
5. Literature review requires SEMANTIC_SCHOLAR_API_KEY (optional but recommended)
6. Plotting requires additional compute and vision model

## Integration Testing Requirements
1. Verify CLI executable in isolated environment
2. Test with minimal valid input (idea + experimental log)
3. Verify artifact structure matches expected
4. Test failure scenarios (missing input, invalid template)
5. Test timeout and cancellation
6. Verify output is deterministic (excluding timestamps)

## Upgrade Procedure
1. Test new commit in isolated environment
2. Verify CLI interface compatibility
3. Check for dependency changes
4. Test with existing Aegis inputs
5. Update pinned commit SHA in this document
6. Update worker Dockerfile
7. Run full integration test suite

## Local Modifications
None - we integrate via CLI interface without modifying upstream code.

## Retrieval Instructions
```bash
# In deployment/workers directory
git clone https://github.com/google-research/paper-orchestra.git paper-orchestra
cd paper-orchestra
git checkout d9bae997e793a015ed38bb1605be9eb58c00284f
pip install -r requirements.txt
```

## Attribution
When displaying generated papers in Aegis UI, include:
> Manuscript generated using PaperOrchestra  
> (Song et al., 2026, https://github.com/google-research/paper-orchestra)  
> Licensed under Apache License 2.0

## Citation
```bibtex
@article{song2026paperorchestra,
  title={PaperOrchestra: A Multi-Agent Framework for Automated AI Research Paper Writing},
  author={Song, Yiwen and Song, Yale and Pfister, Tomas and Yoon, Jinsung},
  journal={arXiv preprint arXiv:2604.05018},
  year={2026}
}
```

---
**Last Updated**: November 30, 2024  
**Maintainer**: Aegis Research OS Phase 12 Integration
