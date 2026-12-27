# Local LLM for Omarchy

An [Omarchy](https://omarchy.org) bar widget to run AI models on your own PC with [Basalt](https://github.com/jesdga95/basalt) or [Magnitude](https://magnitude.dev). Find a model, download it, change how it runs, use it from other tools and delete it, without touching a config file.

![The panel with a model running](docs/running.png)

- **Run and stop**: one model at a time, on either engine. Starting one stops the other.
- **Find models**: search Hugging Face, or paste a link. It lists every version with its size and whether it fits this PC, and picks the best one.
- **Download**: shows progress and speed. Basalt files download in parallel, resume after a cut and are checked against Hugging Face's SHA-256. Magnitude downloads its own.
- **Settings per model**: context size, where long chats are kept (GPU, RAM or SSD), thinking effort, images, and any other Basalt option. Basalt checks them before they're saved, so a bad one never replaces a good one. A new model starts with as much context as fits, until you pick one yourself.
- **Keep graphics memory free**: a slider for how much the models must leave for games and other apps.
- **Live numbers**: tokens per second in the bar while it answers, GPU and RAM use in the panel.
- **Use it elsewhere**: copy the address, model name and key, or open Claude Code on the running model, with the MCP servers you pick.
- **Speed test**, and notifications when a download finishes, a model is ready, one stops by itself or graphics memory runs out.

| | |
|---|---|
| ![Search results](docs/results.png) | ![Versions of a model](docs/versions.png) |
| ![More settings](docs/more.png) | ![General settings](docs/general.png) |

## Install

It needs an NVIDIA card and at least one of the engines, installed by you.

```bash
git clone https://github.com/osszoi/omarchy-local-llm ~/omarchy-local-llm
~/omarchy-local-llm/install.sh ~/basalt
```

The argument is the folder Basalt was unpacked in. Leave it out if you only use Magnitude. The installer links the plugin, puts it on the bar and adds a `local-llm` command.

Basalt models go in the `models` folder next to it, and its settings stay in its own `config.json`, so `basalt serve --config config.json` still works by hand.

## Use

Left click opens the panel, right click stops the model. In the panel:

| Key | |
|---|---|
| `↑` `↓` | pick a model |
| `Enter` | run it |
| `S` | stop it |
| `/` | search, or paste a link |
| `C` | copy the connection details |
| `O` | open Claude Code on it |
| `T` | speed test |
| `X` | delete it, asks first |
| `G` | general settings |

The same from a terminal:

```bash
local-llm status
local-llm search qwen4
local-llm versions https://huggingface.co/owner/model
local-llm run qwen4
local-llm test
local-llm claude
```

`local-llm --help` lists the rest, and `--json` before any command prints JSON.

## Good to know

- **The free graphics memory is set when a model loads.** A game opened later takes from it. You get a warning when it runs low, and *Make room for games by itself* in the general settings unloads the model for you, never in the middle of an answer.
- **"Fits" is a guess for Basalt**, from the file size and the memory free right now. Before running one, the panel asks Basalt itself and tells you what's missing if it can't start. Magnitude gives its own verdict and expected speed.
- **Claude Code asks before it acts** on a local model, except for what your own rules already allow. Its auto mode needs a check that only runs on Anthropic's servers, so it's turned off there. None of your MCP servers are loaded until you pick them in the general settings, and the thinking effort is the one set in the panel.
- **Deleting can't be undone**, only downloaded again. A model Magnitude found in another program's folder isn't deleted.
- **Live speed is only for Basalt.** Magnitude doesn't share it, so the panel shows its last answer's.
- **Chats kept on the SSD** work with Qwen4 and Qwen3.8 Flash-Next. Other models don't show that option.
- Some models need a Hugging Face account: *Sign in* in the general settings, or `local-llm login`. The token is saved where Hugging Face's own tools keep it, and is only ever sent to huggingface.co.
- Models and downloads run as systemd user units (`local-llm-*`), so restarting the shell doesn't stop them. Nothing starts with the PC unless you turn it on.

Settings are in `~/.config/omarchy-local-llm/config.json`.

## Tests

```bash
tests/run-all.sh
```

They draw every page of the panel off-screen and never load a model.

## License

MIT
