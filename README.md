# Agentico

Tell your Windows PC what to do. Hold **Ctrl+Shift+Space**, say what you want and
let go. Agentico looks at the screen and does it step by step, with an arrow of
its own that shows you where. You can also click its icon near the clock and type.

It runs on the engine of [Freefall](https://github.com/walidboulanouar/freefall),
an agent made for the Mac, with a new Windows half.

New here? Open [docs/index.html](docs/index.html) in your browser. It is a guide with
small demonstrations you can click, and it works without internet.

## Install

You need Windows 11 and Python 3.12 or 3.13 (or [uv](https://docs.astral.sh/uv/),
which brings its own). In this folder:

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

Then open **Agentico** from the Start menu. Keep this folder: the app runs from it.

## First start

1. Pick who does the thinking: OpenAI, Anthropic, Google Gemini or OpenRouter, and
   paste your API key. That company bills you for what Agentico uses. **Demo** needs
   no key: it runs a short built-in script so you can see how things look.
2. Read what is sent and to whom, and agree. Nothing is captured before that.
3. Ask for something. It starts in Dry run, which shows each step and changes nothing. Then click **Do it** to have it done for real.

To talk: OpenAI and Gemini keys also turn speech into text. With the others, or to
keep your voice on this PC, download the speech model in Settings (250 MB).

## Modes

| Mode | What it does |
|---|---|
| **Dry run** | Shows each step and where it would act. Changes nothing. |
| **Background** | Works in one app while you keep your mouse and keyboard. An app or page it opens comes to the front when you pause for a moment, and stays behind while you type or move the mouse. |
| **Drive** | Uses your real mouse and keyboard, for apps Background cannot work in. Allow it in Settings first. Move the mouse or press a key and it stops. |
| **Guide** | Points, circles and explains. You do the clicking. |

A hollow arrow only shows a step. A filled arrow does it.

## Staying in control

- **Esc twice** stops everything, in every mode.
- It asks before it sends, deletes, pays or closes something. The question cannot be
  answered by a key you happen to press or by the agent itself, and it cancels when
  the time runs out.
- It never reads or fills in password fields.

The checks before risky steps are rules and a model's judgement. They can miss
something. A model can also say it did something it did not do: look at the result.
Start with Dry run, and stay near the PC for anything that matters.

## What leaves this PC

Only while a task runs, and only to the company you picked:

- pictures of the screen you are working on, or of one app if you choose
  **Only the app I'm using** in Settings. In Background, while the app it works in is
  behind another window, only a picture of that app
- the text and buttons of the app it works in
- what you asked for, and your voice if that company also turns it into text

Password fields are painted over in every picture, and Agentico's own windows are
left out. Keys are kept in Windows Credential Manager. Settings and a log of errors
and refused steps (never what was typed) are in `.agentico` in your user folder. There is no account and no usage tracking.

## Limits

- Programs running **as administrator** cannot be controlled, and Esc twice is not
  seen while one of them is in front. Use Stop in the tray menu.
- Some apps draw their own buttons and tell Windows nothing about them. Background
  has less to work with there; try Drive.
- A browser that other windows cover ignores keys such as Enter and stops drawing
  its page. Let Agentico bring it to the front, or it may work from an old picture.
- While the PC is locked, Agentico cannot see or use anything on the screen.
- To pause a video, Agentico needs one extra step: the first press on a Pause button
  is held back, because models press it by mistake when asked to play something.
- A password field can only be painted over if the app marks it as one.
- The interface is in English. You can speak and type in any language the model knows.

## Remove it

Delete the Start menu shortcut, this folder, and `.agentico` in your user folder.
In Settings, **Delete the saved key** removes a key; you can also do that in
Credential Manager, under `Agentico/`.

## For developers

```powershell
uv venv --python 3.12
uv pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

The tests open small windows of their own and never touch your apps. Tests that press
real keys run only with `AGENTICO_REAL_INPUT=1` and while nobody uses the PC.

- `engine/freefall`: Freefall's engine, which plans, talks to the models and judges
  risk. Every change to it is listed in [engine/CHANGES.md](engine/CHANGES.md).
- `src/agentico/desktop`: seeing the screen, reading controls, clicking and typing.
- `src/agentico/session.py`: the rules of a task. `worker.py` connects everything.
- `src/agentico/ui`: the tray, the arrow and the windows.

The design is in [docs/superpowers/specs](docs/superpowers/specs/2026-12-18-agentico-design.md).

## License

MIT. The engine is © the Freefall authors, also MIT: see [NOTICE](NOTICE) and
[engine/LICENSE](engine/LICENSE).
