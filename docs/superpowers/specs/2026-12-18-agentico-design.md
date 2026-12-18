# Agentico design

Approved in conversation on 18 December 2026. Items marked **(my call)** were
decided while writing this and were not discussed.

## Intent

Freefall gives Mac users an agent they can talk to: hold a key, say what you
want, and it sees the screen and does it. Its Windows preview (v0.3.0) has none
of that experience: a console window, no voice, no companion, real mouse
control refused, and a Start menu app that only plans. Agentico is that Mac
experience, as a separate project, on a Windows 11 PC.

## Goals

- Hold a key, talk, let go, and the task starts. Or click the tray icon and type.
- Always see what it is doing and where it is about to act.
- Always be able to stop it at once.
- Nothing is captured or sent before the user has agreed to who receives it.

## Non-goals for this version

Always-on voice (Live), auto-update, a signed installer, Mac or Linux, MCP
server, saved routines, per-app notes, and drawing answer cards in Guide mode.

## Anti-goals

- Clicking or typing somewhere the user did not expect.
- A confirmation that can be approved by accident, or by the agent itself.
- Slowing the PC down while idle. The target machine has 8 GB of memory and
  integrated graphics.

## Approaches

1. **New Windows app on Freefall's engine (picked by the user).** The engine
   (MIT, Python) keeps planning, model providers, speech to text and the safety
   gate. Agentico adds the Windows half. Trade-off: 30,000 lines we did not
   write, and upstream changes have to be merged by hand.
2. **Everything new.** All our own code, but far longer to build and it starts
   with weaker safety checks.

## How the parts fit

Two processes, connected by a WebSocket on 127.0.0.1:

- **Engine**: `python -m freefall serve`, started and stopped by the app. Gets
  API keys through its environment only. Proves it is ours with the engine's
  existing owner-token handshake.
- **App**: tray, companion, windows, microphone, screen capture, and the code
  that clicks and types. Qt runs on the main thread. The connection, capture
  and actions run on a worker thread, so a slow app never freezes the UI.

The app is Python with Qt (PySide6) **(my call)**: the same language as the
engine, so its command parser and input planner are reused as they are.

### Changes to the engine

The engine is copied to `engine/freefall` with its license. Every change is
listed in `engine/CHANGES.md`:

- It calls itself Agentico, and keeps data in `~/.agentico` so it never mixes
  with an installed Freefall.
- The Windows prompt learns `open "Name"`, which only the Mac prompt had.
- The app may send the list of on-screen controls of the app being worked on
  while sharing the whole screen. Upstream allows it only when one app is shared.
- Background mode is explained to the model on Windows too.

## Behaviour

### Asking

- Hold **Ctrl+Shift+Space** to talk; change it in Settings. Not Ctrl+Space
  (autocomplete in editors) and not Ctrl+Alt (that is AltGr on a French keyboard).
- The microphone is open only while the keys are held.
- Left-click the tray icon for a small panel: type a request, pick the mode,
  see the current task, stop it.

### Modes

| Mode | What happens | When the user moves the mouse or types |
|---|---|---|
| Dry-run (default) | Shows each step and where it would act. Does nothing. | Nothing **(my call)**: no input is posted, so there is nothing to take over |
| Background | Works in one app through Windows UI Automation and messages to that app's windows. The pointer never moves. | Nothing: keep working |
| Drive | Uses the real mouse and keyboard. Needs consent in Settings. | Agentico stops and lets go of held keys |
| Guide | Points, circles and explains. Never acts. | Nothing |

In Background mode a focused field is remembered by Agentico instead of being
focused in Windows **(my call)**: typing goes to that field, and the user's own
focus stays where it is.

Elements are re-read right before acting and refused if they changed. Anything
that is not in the app being worked on is refused in Background mode.

### Safety

- **Esc twice** within a second stops everything, in every mode.
- Sends, deletes, payments, passwords, and closing apps ask first. The question
  shows near the bottom of the screen with Cancel and Allow, and a countdown
  that ends in Cancel. It never takes keyboard focus, so a typed key cannot
  approve it, it ignores clicks in its first half second, and it ignores clicks
  the agent itself made.
- Password fields are never read or typed into, and are painted over in every
  frame before it leaves the app.
- Agentico's own windows are left out of the screenshots.
- Windows running as administrator cannot be controlled by a normal app, and
  Esc may not be seen while one is in front. The README says so.

### What is shared

Settings offers **Whole screen** (default) or **Only the app I'm using**. In the
second, only that app's windows are captured, even if others cover them. No
window means no frame, never a fallback to the whole screen.

Before the first frame, one page names each company that receives the screen,
the voice and the text of the app. Changing to another company asks again.

### Setup

Welcome, then pick a model and paste its key, then read and accept what is
sent, then try a dry run. OpenAI, Anthropic, Gemini and OpenRouter are offered,
plus Demo, which needs no key. Keys are stored in Windows Credential Manager
and are never written to a file or a log.

### Voice and language

- OpenAI and Gemini keys transcribe in the cloud. With any other model, or if
  the user prefers, a speech model downloaded to the PC does it, and the audio
  never leaves it.
- The language is detected, or fixed in Settings (French, Arabic, English and more).
- Text is typed as Unicode characters, so it does not depend on the keyboard
  layout. The interface is in English **(my call)**.

## Testing

- Session logic, modes, stop, confirmation and privacy rules: unit tests with
  fake Windows backends.
- Windows backends: tests against a small fixture window, never the user's apps.
- End to end: the real engine with a scripted model, acting on the fixture.
- A real model cannot be tested until the user adds a key.

## Left to the builder

Visual design of the companion and panels, module layout, capture timing,
and the order of work.
