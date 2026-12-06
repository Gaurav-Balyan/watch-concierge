# Alexa skill "home cinema" (Phase 10e)

"Alexa, ask home cinema to play The Friend" → the Alexa-hosted skill (free, no AWS account) posts
`play The Friend` to the free Azure Web PubSub hub → Agent A at home (Telegram bot window, `[voice] listening`)
plays it and writes the details to your Telegram chat.

The skill stays in **Development**: never published, so only your Amazon account can use it. Cost: $0.

| File (this repo) | Goes to (console, Code tab) |
|---|---|
| `models/interaction-model.json` | Build tab → Interaction Model → JSON Editor |
| `lambda/lambda_function.py`, `skill_logic.py`, `hub.py`, `requirements.txt` | `lambda/` folder, same names |
| `lambda/config.py` (made by `python -m tools.alexa_config`, git-ignored) | `lambda/config.py` |

## Steps
1. https://developer.amazon.com/alexa/console/ask, sign in with the **same Amazon account as your Echo / Alexa app**.
2. **Create Skill**: name `Home Cinema`, locale **English (IN)** (the language your Echo uses), experience
   *Other* → model **Custom** → hosting **Alexa-hosted (Python)**, region *US East (N. Virginia)* → template
   **Start from Scratch** → Create. Wait about a minute.
3. **Build** → Interaction Model → **JSON Editor** → replace everything with `models/interaction-model.json` →
   **Save** → **Build skill**.
4. **Code**: replace `lambda_function.py` and `requirements.txt`; **New File** `lambda/skill_logic.py`,
   `lambda/hub.py`, `lambda/config.py` with the repo's contents → **Save** → **Deploy**.
5. **Test** → set *Skill testing is enabled in* **Development** → type `ask home cinema to play The Friend 2025`.
6. Speak to the Echo or the Alexa app: "Alexa, ask home cinema to play The Friend 2025".

## Answering the concierge's questions by voice
When a play needs a choice ("Drishyam is on Prime Video, shall I play it there?", "Netflix or Prime?"), the question
arrives in Telegram. Answer there, or by voice:
"Alexa, tell home cinema **yes**" / "**no**" / "**Prime**" / "**number two**" / "**the second one**".

## Volume
"Alexa, tell home cinema **louder**" / "**quieter**" / "**volume up by ten**" / "**volume twenty**" / "**mute**" /
"**unmute**" / "**what's the volume**". Plain "Alexa, volume up" changes the ECHO, not the TV. Never above
VOLUME_MAX (90) in Agent A's config; the TV is never switched on for this.

## Pause, resume, "is the TV on?"
"Alexa, tell home cinema **pause**" / "**resume**" / "**continue**" / "**is the TV on**".
For these and the volume, Alexa waits a few seconds for Agent A's answer and SPEAKS it ("Volume 30 to 35",
"Paused"); plays and searches still answer in Telegram. This needs `websocket-client` (in requirements.txt).

## If something goes wrong
- "Your home system isn't online": the Telegram bot isn't running, or its window doesn't say `[voice] listening`.
- "This skill isn't set up yet": `config.py` is missing in the console, or the file was not deployed.
- Logs: Code tab → **CloudWatch Logs** (lines start with `[skill]`).
- Key leaked or rotated: `az webpubsub key regenerate -n wps-streamwise-b2327a -g rg-streamwise --key-type primary`,
  then run `.\azure\setup-voice-hub.ps1` and `python -m tools.alexa_config` again and re-paste `config.py`.
