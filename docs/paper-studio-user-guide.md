# Paper Studio — user guide

Paper Studio drafts a LaTeX manuscript from the material in your project: documents you have
uploaded and notes you write. It produces a PDF you can read, the LaTeX source to edit, and a
BibTeX file.

It writes a **first draft to work from**, not a finished paper. Read everything it produces, check
every claim against your sources, and check the references yourself. Section "What to check"
below lists what to look for.

## Before you start

- You need the **editor** or **owner** role on the project. A **viewer** can open papers and
  download files, but not create or generate.
- Upload the documents you want the paper to draw on (**Documents** tab) and wait until they show
  **Ready**. The app only offers processed documents.
- Generation needs an administrator to have set up the worker and a language-model key. If it
  has not, a paper can be created and queued, but the job will not start, or it will fail with
  "Paper generation is not configured on this server." Ask your administrator; see
  [`paper-studio.md`](./paper-studio.md).

## Write a paper

1. Open the project and choose **Paper Studio**, then **New paper**.
2. Fill in:
   - **Title**: up to 500 characters.
   - **Type**: conference paper, journal article, technical report or workshop paper.
   - **Template**: the LaTeX style to use (for example CVPR 2025 or ICLR 2025). The list depends
     on what your administrator installed.
   - **Research objective**: the question the paper answers and why it matters.
   - **Methodology summary**: how the work was done: data, models, evaluation.
3. Choose **Create draft**. The paper appears in the list as **Draft**.
4. Open it and add **Research materials** (below).
5. Choose **Generate manuscript**.

The objective and methodology are the main instructions the writer receives. Specific ones give a
better draft than "a paper about our experiments".

## Research materials

A paper can only use what you attach to it. It needs at least one item.

- **Add a project document.** Pick any processed document from the same project. Its extracted
  text is used. A document from another project can never be added, even by someone who knows
  its id.
- **Add a note.** Give it a title and paste text: results tables, an experiment log, observations.
  Notes go in as you wrote them and can be up to about 50 000 characters.

Put the **results** the paper must report in a note or document. The writer cannot invent your
numbers, and it writes only about what it is given.

Figures are not extracted from documents yet. A paper is text, tables and references.

## Generation

**Generate manuscript** queues a job. The job's status shows beside the button:

| Status | Meaning |
| --- | --- |
| Queued | Waiting for a free worker |
| Preparing, Generating, Compiling | Running. The current stage is shown. A run commonly takes several minutes and can take much longer |
| Completed | Files are ready |
| Failed | See the message under the status. You can start another run |
| Cancelled | Stopped by you |

You can leave the page. The job keeps running, and the list refreshes itself while anything is in
progress. Only one run can be active per paper; the server refuses a second until the first ends.

**Cancel** stops a queued job at once, and asks a running one to stop. The generation process is
shut down, so a cancelled run stops spending credit. Nothing from a cancelled run is kept.

A failed run does not remove an earlier good version: that stays available.

## Download

Under **Manuscript files**:

| File | Use |
| --- | --- |
| PDF | Read it, share it |
| LaTeX source | Edit in your own editor |
| BibTeX | The reference list |
| Full output (zip) | Everything the run produced, to compile or archive |

Each **Generate a new version** adds a version; earlier ones are not overwritten.

## What to check

The draft is produced by language models. Expect to review:

- **Every number and claim** against your sources. A fluent sentence is not a verified one.
- **References.** They are not verified against your documents or the literature in this version,
  and the references list in the app stays empty. Check each citation exists and says what the
  text claims.
- **Missing pieces.** Sections for which you supplied no material will be thin or generic.
- **Template fit.** Open the PDF and the source and check the layout and page limit for your
  venue.

The writer is PaperOrchestra, a research system from Google
([paper-orchestra](https://github.com/google-research/paper-orchestra), Apache 2.0). Acknowledge its
use as your venue requires.

## Who can do what

| Action | Viewer | Editor | Owner |
| --- | :-: | :-: | :-: |
| Open papers, see jobs, download files | ✓ | ✓ | ✓ |
| Create, edit and delete papers | | ✓ | ✓ |
| Add materials, generate, cancel | | ✓ | ✓ |

Deleting a paper removes its versions and files. Deleting the project removes all of its papers.
Neither can be undone.

## Troubleshooting

| You see | Likely cause | What to do |
| --- | --- | --- |
| "Add at least one input source before generating." | The paper has no materials | Add a document or note |
| "Paper generation is already in progress." | A job is still active | Wait, or cancel it |
| Stays **Queued** for a long time | No worker running, or it is busy with another job | Ask your administrator to check the worker |
| "Paper generation is not configured on this server." | No model key, or the engine is not installed | Administrator task |
| "The paper generation engine failed." | The upstream engine stopped with an error | Try again. If it repeats, send the time to your administrator, who can find the cause in the worker log |
| "Paper generation timed out." | The run exceeded the server's time limit | Use less material, or ask for a longer limit |
| "Generation was interrupted too many times." | The worker kept restarting during the run | Administrator task |
| "This paper was not found." | It was deleted, or you are not in the project | Check the project and your access |
| Can't add a document | It is still processing or failed | Wait for **Ready**, or retry it on the Documents tab |

Messages deliberately omit technical detail. The full cause is in the server log.
