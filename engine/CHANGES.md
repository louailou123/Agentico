# The engine

`freefall/` is the Python engine of [Freefall](https://github.com/walidboulanouar/freefall),
version 0.3.0, commit `67d3757`, copied on 18 December 2026. MIT License, see `LICENSE`.
The folder keeps its original name so upstream changes are easy to compare.

## Changes made for Agentico

| Where | What |
|---|---|
| `home.py` (new), `config.py`, `server/__init__.py`, `safety/acting.py`, `audio/local_speech.py`, `providers/chatgpt.py` | All data and settings are in `~/.agentico` (`AGENTICO_HOME` overrides it). `~/.freefall`, `~/.config/freefall` and `./freefall.toml` are never read. |
| `brain/prompt.py`, `brain/loop.py` | On Windows the model is told about `open "Name"`, as upstream does on the Mac. |
| `brain/prompt.py`, `brain/loop.py` (`WINDOWS_BACKGROUND_OPENED`), `server/session.py` | On Windows the model is told how Background mode works there. |
| `server/session.py` (`reads_elements`) | The app that started the engine may send the controls of the app being worked on while it shares the whole screen. Upstream accepts them only with one shared app. Any other client is still refused. |
| `server/dispatch.py` (`RECOVERY_HINTS`) | Four more refusals the model may work around: `background_keys`, `background_no_field`, `off_target_window`, `open_no_window`. Nothing was done for any of them. |
| `server/dispatch.py` (`refuses_unseen_page`), `brain/loop.py` | Lines written in the same reply after `open "https://..."` do not run: the model has not seen the page. Upstream ran them, and asked the user about them. |
| `server/dispatch.py` (`refuses_pause`), `brain/loop.py` | The first press on a Pause button in a task does not run, and the model is told that it is playing already. If it writes the line again, it runs. |
| `audio/local_speech.py` (`transcribe`) | A fixed language is passed on to Whisper too. Upstream always let Whisper guess. |
| `providers/*`, `server/*`, `instant.py`, `brain/*` | It calls itself Agentico to the user and to model providers. |

The safety gate's rules (`safety/gate.py`) are unchanged.
