# Local AI Studio

[Español](README.md) · **English**

[![CI](https://github.com/Terminator2424/local-ai-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/Terminator2424/local-ai-studio/actions/workflows/ci.yml) [![Quality Gate](https://sonarcloud.io/api/project_badges/measure?project=Terminator2424_local-ai-studio&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=Terminator2424_local-ai-studio) [![Reliability](https://sonarcloud.io/api/project_badges/measure?project=Terminator2424_local-ai-studio&metric=reliability_rating)](https://sonarcloud.io/summary/new_code?id=Terminator2424_local-ai-studio) [![Security](https://sonarcloud.io/api/project_badges/measure?project=Terminator2424_local-ai-studio&metric=security_rating)](https://sonarcloud.io/summary/new_code?id=Terminator2424_local-ai-studio) [![Maintainability](https://sonarcloud.io/api/project_badges/measure?project=Terminator2424_local-ai-studio&metric=sqale_rating)](https://sonarcloud.io/summary/new_code?id=Terminator2424_local-ai-studio) [![Release](https://img.shields.io/github/v/release/Terminator2424/local-ai-studio)](https://github.com/Terminator2424/local-ai-studio/releases/latest)

100 % local AI assistant for Windows: it summarizes PDFs with formulas and code without making anything up, answers questions about your own documents citing the page, chats, helps you study, transcribes audio, generates and edits images, and can run simple actions on your PC only with your permission. Nothing you type and none of your documents leave your computer: no cloud, no accounts, no telemetry.

Designed for an 8 GB GPU (RTX 4060) and 16 GB of RAM, but it adapts to the hardware it detects. Simple interface: white background, optional dark mode, red accent.

![Demo: summarize a PDF and ask it questions with the page cited](docs/img/demo.gif)

![Documents: answers with the page cited](docs/img/documentos.png) ![Chat with model and role selector](docs/img/chat.png)

## What it does

| Section | What it does |
|---|---|
| **Summarize PDF** | PDF → faithful Markdown (code, tables, LaTeX formulas rebuilt from the PDF itself) with verification and a fidelity report. Exports `.md`, `.pdf` and `.docx`. Folder queue with resume. |
| **Documents** | Ask your PDFs: hybrid search (words + meaning), answers with the page cited, and a check of citations and figures. You choose which documents to ask. |
| **Chat** | 6 models with descriptions (Llama 3.1 by default), roles (tutor, programmer, defensive security…), history, images for the vision model, Markdown + LaTeX. Tools switch. |
| **Study** | Flashcards (CSV for Anki), practice questions and step-by-step exercises with every equality marked ✓ / ✗ / ⚠. Runs code in a sandbox. |
| **Generate image** | Stable Diffusion 1.5 and SDXL in fp16, batch 1–4, seed, save, copy, send to the editor. |
| **Edit image** | Crop, rotate, resize and filters with live preview; saves PNG, JPEG or WebP. |
| **Transcribe audio** | Turns videos or audio (MP4, MP3, WAV…) into text, 100 % locally, with faster-whisper; progress, cancel and optional summary. |
| **Settings** | GPU/VRAM/PyTorch diagnostics, model manager, storage with safe cleanup and network barrier status. |

The full inventory, with its limits, is in [docs/CAPACIDADES.md](docs/CAPACIDADES.md) (Spanish).

## Windows installer

Download **LocalAIStudio-Setup-1.1.0.exe** from [Releases](https://github.com/Terminator2424/local-ai-studio/releases/latest) and follow the wizard (it does not need administrator rights). You need [Ollama](https://ollama.com/download) for chat, documents and summaries.

- **Included:** Summarize PDF, Documents, Chat, Study and Edit image.
- **Not included:** image generation and audio transcription (they need PyTorch and faster-whisper). Use the full install below for those.
- Windows SmartScreen may warn about an «unknown publisher» because the installer is not digitally signed. Click «More info» and «Run anyway»: the code is open and the installer is built with `installer/build_installer.ps1`.
- Your data (summaries, conversations, settings) is kept when you update or uninstall.

![Installer wizard](docs/img/instalador.png) ![Model manager](docs/img/modelos.png)

## Quick start (full install, Windows 10/11)

1. Install [Ollama](https://ollama.com/download) and Python 3.12.
2. Double-click `instalar.bat`: it creates the environment, installs the dependencies and finishes with a diagnostic that tells you what is missing (Ollama, models, GPU) and the exact command to fix it. Or by hand:

```
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
```

3. Open the app by double-clicking `run.bat` (or `venv\Scripts\python.exe -m local_ai_studio`). The first time it creates `config.yaml` from `config.example.yaml`.
4. Download the models from **Settings → Model manager** (pick Minimum, Recommended or Complete, with sizes and free disk space shown), or by hand:

```
ollama pull llama3.1:8b
ollama pull qwen2.5:7b
ollama pull qwen2.5vl:7b
ollama pull nomic-embed-text
```

To generate images, also install PyTorch with CUDA (the PyPI build is CPU-only) and the diffusion libraries: the steps are in `requirements-images.txt`. Check in Settings that PyTorch says «with CUDA».

Something wrong? `venv\Scripts\python.exe -m local_ai_studio --doctor` prints a diagnostic (dependencies, GPU, Ollama and models).

## Documentation

| Document | What for |
|---|---|
| [docs/CAPACIDADES.md](docs/CAPACIDADES.md) | Everything the app does, section by section, and what it does not do |
| [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md) | Layers, threads, the «Summarize PDF» flow, video memory and design decisions |
| [docs/AUDITORIA.md](docs/AUDITORIA.md) | Technical audit: rating, fixed findings and known debt |
| [SECURITY.md](SECURITY.md) | Threat model, defenses, tests and honest limits |
| [CONTRIBUTING.md](CONTRIBUTING.md) | How to contribute and what a change must satisfy |
| [CHANGELOG.md](CHANGELOG.md) | Version history |

(Most documents are in Spanish.)

## Security in one line

A network barrier that blocks every connection that is not to localhost, a viewer with no external images or links, downloads only from closed lists and verified with SHA-256, an app that never installs packages on its own, and an actions assistant that never writes, runs or opens anything without showing you the exact action. Details and limits in [SECURITY.md](SECURITY.md).

## Fidelity: why you can trust the summary

A 7B model hallucinates when it rewrites a lot of technical text. That is why the default level, *Clean text*, does not let any model rewrite the content: it is extracted and checked. Formulas are rebuilt from the source, the size and the baseline of every symbol in the PDF; they are also read twice with vision and compared; figures, numeric strings, identities (sympy) and code are verified with code. What cannot be verified is marked with ⚠ and says which symbol differs.

## Quality

```
python -m pip install -r requirements-dev.txt
python -m ruff check .                                   # 0 errors
python -m mypy local_ai_studio                           # 0 errors
python -m unittest discover -s tests                     # 377 tests, no Ollama or GPU needed
python -m bandit -r local_ai_studio app.py -ll           # 0 findings
```

Continuous integration (GitHub Actions) runs the same on every change and requires a minimum test coverage. SonarCloud analyzes every commit. The UI is tested by opening the real window in a separate process with temporary data.

## Structure

```
app.py                       entry point (same as python -m local_ai_studio)
instalar.bat · run.bat       double-click install · launcher
check.bat · build_exe.bat    all quality checks · .exe packaging
installer/                   Windows installer (Inno Setup) and screenshot generator
config.example.yaml          configuration and prompts template (config.yaml is local)
local_ai_studio/
  core/    paths, config, Ollama client, network barrier, VRAM, storage, Markdown viewer, export, model catalog
  pdf/     extraction, formulas from glyphs, verification (sympy), cleanup, summarizer
  chat/    Ollama engine, SQLite history, roles, safe rendering
  agent/   path policy, tools, permission loop, sandbox
  rag/     hybrid document index and answer checking
  study/   flashcards and step verification
  images/  catalog and verified download, generation (diffusers), editing (Pillow)
  audio/   local transcription (faster-whisper) and verified model download
  ui/      main window and pages (CustomTkinter)
tests/                       test suite
docs/                        capabilities, architecture and audit
```

User data (outside git): `config.yaml`, `resumenes/`, `imagenes/`, `conversations/`, `outputs/`, `models/`, `workspace/`, `transcripciones/`, `logs/`. With `LOCAL_AI_STUDIO_HOME` you can move them all to another folder.

## FAQ

**Does it have ethical restrictions, or does it need training?** Restrictions and knowledge live in the weights of each model (Llama, Qwen, Gemma, Mistral), as a result of their training; the app neither adds its own filters nor removes them. Each model applies its own alignment policy, so you can pick the one that fits your task from the chat selector and check its license and terms of use. A model's knowledge ends at its training date; that is why the app verifies with code what can be verified (formulas, figures) in PDF summaries. For your own documents you do not need to train anything. For legitimate security work there is a «Security (defensive)» role.

**Can it control the whole PC?** No, and that is deliberate: eight closed tools, and those that change something ask for your permission showing the full action. See docs/CAPACIDADES.md.

**Model licenses.** Stable Diffusion 1.5: CreativeML OpenRAIL-M; SDXL: CreativeML OpenRAIL++-M; Ollama models, each its own. Read them before any commercial use.

## License

MIT for the code in this repository. The models you download have their own licenses.