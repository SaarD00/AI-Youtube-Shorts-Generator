# CLAUDE.md

## Always review the script before making a video

Never run the full pipeline in one go (`python main.py` / `--upload` without
`--script`). Every video is made in two steps, with a review in between:

1. Claude writes the script itself, not Gemini (the user asked for this):
   - Pick a topic: a fun, surprising fact from science, history, nature, space
     or technology about something a big part of the world knows or cares
     about (the Moon, sharks, volcanoes, the pyramids, chocolate, sleep, the
     human body). Not a local or niche story, a dry technical update, or
     something only specialists care about. Test: would people in the US,
     Europe, India and Brazil alike want to tell a friend about it?
     Read `assets/topic_history.json` and the pending `assets/scripts/draft_*.json`
     so no topic repeats. For a news topic, `python -m modules.trends` lists
     today's trend candidates (it does not use Gemini); pick one with a safe
     explainer angle, and set `kind`, `trend` and `trend_source` in the script.
   - Research it with WebSearch. Put the facts used into `research_brief`
     and the source URLs into `research_sources`.
   - Write the script as JSON in the scratchpad, with the fields Gemini's
     script has. See the README section "Writing a script yourself" for the
     format. Follow the rules in `ContentBrain.generate_script` in
     `modules/brain.py`: hook, story arc, 3rd person, max 22 words per scene,
     8-9 scenes / 110-140 words (6-7 / 85-110 for news), visuals.
   - Then edit the narration, `metadata.title` and `metadata.description`
     with the `humanizer` skill (`.claude/skills/humanizer/SKILL.md`; the user
     asked for this): cut the AI-writing patterns it lists and give the lines
     some voice. For these Shorts: stay in the 3rd person (skip its "use I"
     advice), keep every fact exactly as researched (the voice comes from
     rhythm and concrete detail, never from claims the research doesn't
     back), and stay within the word limits above. Where the skill and
     `generate_script`'s rules disagree, `generate_script` wins.
   - Always write `metadata` (title under 70 characters, description, tags):
     a draft without a title does not render.
   - `python main.py --from-file <file>` checks the script and saves it as
     `assets/scripts/draft_<timestamp>.json` with `"approved": false`.
   Claude does every part Gemini used to do (topic, research, script, review,
   titles); the user asked for this. Gemini is turned off (`USE_GEMINI` is not
   set), so `--script-only` refuses to run. Don't turn it on.
2. Read every draft in full and review it, also your own:
   - Topic: passes the test in step 1: known around the world, a genuinely
     fun or surprising fact, nothing boring. If it doesn't, delete the draft
     and pick another topic; editing won't fix a dull topic.
   - Hook: concrete, surprising, under ~14 words, honestly paid off later.
   - Facts: every number, date, name and superlative ("biggest", "first",
     "only") is backed by `research_brief` and confirmed by at least two
     independent reliable sources (a primary source such as NASA, a journal
     or a museum, or a major encyclopedia or newspaper). Check surprising
     claims hardest, and leave out popular myths ("we only use 10% of our
     brain"). Cut or soften anything not confirmed. Record it in the draft
     as `"fact_check"`: a list of `{"claim": "...", "sources": ["url", ...]}`,
     one entry per fact in the narration. `--script` refuses a draft without it.
   - Flow: each scene follows from the one before; the main point answers the
     hook; no filler or repetition; the ending is a complete sentence that
     loops back into the hook, with no call to subscribe.
   - Writing: none of the humanizer skill's patterns are left (puffed-up
     significance, "testament", "not just X, it's Y", forced lists of three,
     em dashes, promo words like "stunning", a vague upbeat ending), and the
     narration sounds like a person talking, not a press release.
   - Safety: nothing about crime, tragedies, partisan politics, medical or
     financial advice, or a private person.
   - Visuals: pictures and footage are fun and eye-catching (dramatic,
     colourful, the thing in action, a surprising close-up or scale) and stay
     on the video's topic. They don't have to show exactly what the sentence
     says or look scientific, but must never contradict it (the wrong planet
     or animal). The picture search already skips diagrams, maps, charts and
     scans and prefers Commons' featured and quality photos. No real people's
     names or logos. `image` searches must be specific and
     multi-word ("planet Mars Hubble", not "Mars": that one found an albatross
     holding a Mars chocolate bar). Check `subject` the same way: it is the
     fallback picture search for the hook, main-point and last scenes. A name
     shared with other things ("Kelvin wave" found Kelvin-Helmholtz clouds and
     ship wakes; "El Niño" also found a painting called "El niño enfermo",
     "the sick child") needs the full Wikipedia title ("El Niño–Southern
     Oscillation").
     Avoid picture searches that can return photos of real people (events,
     launches, teams).
   Fix problems by editing the scene text in the JSON, then set
   `"approved": true`. Tell the user what was changed and why. If a draft cannot
   be fixed, delete it and write a new one.
3. Render (and upload) only an approved draft:
   `python main.py --script assets/scripts/draft_<timestamp>.json`.
   The draft gets `"rendered_to"` afterwards, so it cannot be rendered twice.
   A Commons picture that keeps coming up wrong can be ruled out by adding its
   file title ("File:....jpg", printed in the render log) to the draft's
   `"avoid_pictures"` list.
   Before uploading, look at a contact sheet of the video
   (`ffmpeg -i assets/final/<name>.mp4 -vf "fps=1/2,scale=216:384,tile=9x2" -frames:v 1 sheet.jpg`)
   and check every picture is on topic, fun to look at and never contradicts
   what is being said. Upload afterwards with
   `modules.publisher.YouTubeUploader` using the title/description/tags in the
   video's `.json` sidecar (call `load_dotenv(".env")` first: the publisher does
   not load `.env` itself). So render step 3 without `--upload`.

## Parkour-story videos (second channel)

`story.py` makes a made-up story narrated over Minecraft parkour gameplay for a
separate YouTube channel (profile `parkour`). Same two-step rule:

1. Claude writes the stories itself, not Gemini (the user asked for this).
   Write each story as JSON in the scratchpad:
   `{"premise": "...", "genre": "...", "mood": "upbeat", "scenes": ["hook", "...", ...],
   "title": "...", "teaser": "...", "tags": [...]}` (mood is one of mysterious,
   epic, upbeat, dramatic, calm; 7-12 scenes, scene 1 is only the hook). Then
   `python story.py --from-file <file>` saves it as
   `assets/scripts/story_<timestamp>.json` with `"approved": false`.
   First read `assets/story_history.json` and the pending `story_*.json` drafts
   so no premise or kind of story repeats. Vary the kind of story (the
   `GENRES` list in `modules/story.py` has ideas). Edit the scenes, title and
   teaser with the `humanizer` skill too (first person is right here), within
   the rules in `modules/story.py`. `python story.py
   --script-only` (Gemini) refuses to run while Gemini is off.
2. Review every story in full, also your own:
   - Hook (scene 1, also the on-screen title card): a concrete, strange
     situation, at most 16 words, not a question.
   - Story: escalates, no filler or scenery lists; the twist re-frames the hook
     and is set up earlier; the last line is a complete sentence with no
     "part 2" or call to subscribe. About 120-175 words (`checks` lists problems).
   - Writing: the same humanizer check as for the Shorts.
   - Safety: fiction, never presented as true; family-friendly (kids watch
     Minecraft): no crime, violence, injury, death, illness, romance drama,
     alcohol, money advice, politics, religion; no real people, brands or apps.
   - Metadata: `metadata.title` and `teaser` match the story without spoiling
     the twist.
   Fix by editing the scene text, set `"approved": true`, and tell the user what
   was changed and why.
3. `python story.py --script assets/scripts/story_<timestamp>.json` renders to
   `assets/final_parkour/`. Look at a contact sheet (captions readable, title
   card on screen during the hook, gameplay not frozen or black), then
   `python story.py --upload assets/final_parkour/<name>.mp4`. It uploads to the
   story channel only; never upload these with `upload.py` or the main uploader.

Gameplay comes only from the user's own recordings in
`assets/backgrounds/parkour/`; never download other creators' parkour videos.

## No unattended runs

Every video and story is made in a Claude Code session. The GitHub Actions
workflow has no schedule, and with Gemini off, `main.py` without `--script`,
the generation step of `daily_pipeline.py` (it only uploads), the web app's
Generate button and `upload.py --generate-meta` stop with a message.
`upload_scheduled.py` skips a video that has no saved title (an older video
without a `.json` sidecar). To upload one, Claude writes its metadata into
`assets/final/metadata_review.json` as a list of
`{"filename": "...", "title": "...", "description": "...", "tags": [...]}`.

## Running locally

- Windows: set `PYTHONIOENCODING=utf-8` before running Python scripts, or emoji
  in the logs crash the console with `UnicodeEncodeError`.
- Uploads need `YOUTUBE_CLIENT_ID` / `YOUTUBE_CLIENT_SECRET` /
  `YOUTUBE_REFRESH_TOKEN` in `.env`; about 6 uploads per day fit the API quota.
