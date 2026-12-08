# Getting more views: findings and experiments

What was learned about views on the main channel ("Intellectual Mommy"), what
was changed to get more of them, and what to try next. Add a new section per
attempt, and fill in the result of the last one before starting the next.

## How to read the numbers

- View counts: YouTube Data API `videos.list` (`part=statistics`), live.
- Retention (average % viewed, engaged views): YouTube Analytics API. It lags
  about 2 days, so a short has no retention data until then.
  `python -m modules.analytics` refreshes `assets/performance.json`.
- Shorts are judged on two things: how many viewers swipe away in the first
  seconds (the first frame and the hook) and how much of the video the rest
  watch (length, pacing, the loop back into the hook).

## 2026-12-05: where the channel stood

12 shorts uploaded between Dec 3 and Dec 5. Views on Dec 5, 22:30:

| Uploaded | Views | Length | Kind | Title |
|---|---:|---:|---|---|
| Dec 4 18:16 (batch of 3) | 624 | 34 s | news | The invisible waves driving El Niño |
| Dec 4 17:02 (pair) | 218 | 36 s | news | How NASA's Europa Clipper steals energy to reach Jupiter |
| Dec 4 17:02 (pair) | 123 | 35 s | news | Gaia telescope reveals the secret behind stars circling nothing |
| Dec 5 02:10 | 36 | 57 s | evergreen | Why ancient Roman concrete heals its own cracks |
| Dec 3 23:55 | 33 | 42 s | evergreen | Are there really giant forests on Mars? |
| Dec 4 21:51 (batch of 4) | 9 | 30 s | news | This ship sank 2,400 years ago and its mast still stands |
| Dec 4 21:39 (batch of 4) | 6 | 33 s | news | The truth about lighting the night with space mirrors |
| Dec 4 21:40 (batch of 4) | 4 | 32 s | news | Deep-sea anglerfish use a glowing trap in the dark |
| Dec 4 21:47 (batch of 4) | 4 | 37 s | evergreen | Why we only ever see one side of the Moon |
| Dec 4 18:16 (batch of 3) | 3 | 30 s | news | AI wants space data centers, but there's one giant catch |
| Dec 4 18:16 (batch of 3) | 0 | 29 s | news | Why octopus intelligence is built outside the brain |
| Dec 5 22:31 | 0 | 37 s | evergreen | How this tiny animal turns into glass to survive |

The channel had 1 subscriber. Of the 16 views Analytics had counted so far,
11 came from the Shorts feed.

Findings (12 videos is little data, so these are leads, not proof):

1. **Topics tied to real news did best.** The three with over 100 views are all
   news about space or the Earth (El Niño, Europa Clipper, Gaia). No evergreen
   short passed 36 views.
2. **Batch uploads did badly.** The 4 shorts uploaded within 12 minutes on
   Dec 4 evening got 4-9 views each; 2 of the 3 uploaded together at 18:16 got
   0 and 3. The pair at 17:02 did fine, so this may be the topics, not the
   batching, but uploading one short at a time costs nothing.
3. **Retention is low where it is known.** Only Mars has Analytics data: 42 s
   long, 31% watched on average (13 s), and half the views were swiped away
   (8 engaged views of 16). The Roman concrete short was 57 s, the longest yet.
4. **The first frame is a still photo in a box.** A landscape picture sits in
   the middle third of the screen over a blurred copy of itself, with a slow
   10% zoom. It reads like a slideshow, which may cost swipes. Not changed yet
   (see "Next ideas").
5. **No music.** `assets/music/` does not exist, so every short is rendered with
   the voice only ("No music in assets/music — rendering voice only" in the
   render log).
6. **ElevenLabs is out of credits.** 13 of 10,000 left on Dec 5, so renders fall
   back to the edge-tts Ava voice. That is why the last 3 shorts used Ava.
7. **The avatar covers the content.** In scenes without a picture, the cartoon
   avatar in a living room plays instead of anything about the topic. The best
   short (El Niño) had none: all its middle scenes had pictures.

## Attempt 1 (2026-12-05): Geminids short

Draft `assets/scripts/draft_20261205_223850.json`, rendered to
`assets/final/short_20261205_225443.mp4` (34.6 s, edge-tts Ava, no music,
no avatar). It took 3 renders to get every picture right; the draft's
`review_notes` say what each contact sheet showed.

What was done differently, and why:

- **Timely topic with rising search.** The Geminid meteor shower peaks the night
  of Dec 13-14, 2026, so searches for "Geminids 2026" climb every day until
  then. It came from today's Google News feed ("Geminids could bring 150 meteors
  an hour"). Space topics are the channel's best so far.
- **A real mystery as the hook.** "December's best meteor shower comes from an
  asteroid, and nobody knows exactly how." (13 words). It is paid off: the
  parent, Phaethon, is a rock, its tail is sodium gas, and the stream holds far
  more rock than it can shed, so it probably came from a breakup nobody saw.
- **Shorter.** Kind "news": 7 scenes, 110 words, about 33 s, against 42-57 s for
  the evergreen ones.
- **Useful to share.** The peak date and rate (up to 120 an hour) are in scene
  2 and the description.
- **A loop ending.** "...a crumb from a breakup nobody saw." runs straight into
  the hook on replay.
- **Search title and tags.** "☄️ Geminids 2026: the meteor shower science can't
  fully explain", with tags such as "geminids 2026" and "geminid meteor shower
  2026".
- **The strongest first frame.** The hook's picture search names the Kitt Peak
  photo (many Geminid streaks over the Milky Way). The top Commons hit was a
  podcast poster, the "Geminids 20181214" series shows star trails (not
  meteors), and the Trona Pinnacles photos are nearly black, so those are in
  `avoid_pictures`.
- **Every scene shows the topic.** Every middle scene has a picture search, so
  the avatar has no slot. Scene 4 shows the real telescope image of Phaethon,
  then its orbit; scene 5 shows the Sun (stock "sun surface" had returned a
  mountain lake). The ending runs out of new Geminid photos and falls back to
  the opening Kitt Peak photo, so the replay loops visually.
- **Upload alone, at a US-friendly hour.** Not batched with other shorts.
- Not changed: the voice is edge-tts Ava (ElevenLabs out of credits), and there
  is still no music.

Uploaded: Dec 6 at 00:22 as a private video scheduled to go public on **Sunday
Dec 6 at 18:00 CET** (17:00 UTC, noon US Eastern), video id `uN6GvN98l_4`
(https://youtube.com/shorts/uN6GvN98l_4). The tardigrade short went up on
Dec 5 at 22:31, so this is about 19.5 hours after the previous short.
YouTube publishes it at that time: `YouTubeUploader.upload(..., publish_at=...)`
sets `status.publishAt`. Nothing on this computer needs to run at 18:00.

Early reading: **240 views** on Dec 6 at about 23:00 CET, 6 hours after going
public. For comparison, El Niño, the best short so far, had 624 views about 28
hours after upload (678 on Dec 6).

Result: _fill in on about Dec 8 (2 days after it goes public): views, average %
viewed, engaged views, and how it compares with El Niño's 624._

Lessons about pictures from this attempt (they apply to every short):

- Scenes without an `image` get stock footage, and the avatar takes up to two
  of them. Give every middle scene an `image` to keep the video on topic.
- The hook, main-point and last scenes take the `subject` pool first, ranked
  by the scene's search, so a bad photo in that pool shows up there even when
  the scene's own search names a better one. Put the pool's bad photos in
  `avoid_pictures` (list the pool with `ImageFinder(...).subject_pool()`).
- When a key scene runs out of pictures, it reuses the opening picture. On the
  last scene this loops the video back to the first frame, which suits a replay.

## Attempt 2 (2026-12-06): three shorts, one a day

Same recipe as Attempt 1 (timely space/sky topics, kind "news", every middle
scene has a picture, loop ending, scheduled alone at 18:00 CET), repeated on
three days in a row so the results can be compared with each other and with the
Geminids. All three voiced by edge-tts Ava (ElevenLabs still had 13 credits),
no music, no avatar.

| Goes public (17:00 UTC) | Video | Length | Topic | Why this topic |
|---|---|---:|---|---|
| Mon Dec 7 | [sp69HLW6MQ4](https://youtube.com/shorts/sp69HLW6MQ4) | 36.5 s | 🌇 Why the earliest sunset is NOT on the shortest day | Goes public the day of New York's earliest sunset (Dec 7-8, 4:28 pm). A paradox people notice themselves. Sky, not space news. |
| Tue Dec 8 | [yaO1W-z59rY](https://youtube.com/shorts/yaO1W-z59rY) | 34.5 s | 🌑 China just sampled an asteroid that might be a piece of the Moon | Fresh news (Dec 5) with an open question; the hook is Tianwen-2's own photo of the asteroid. |
| Wed Dec 9 | [xtbf4940cK8](https://youtube.com/shorts/xtbf4940cK8) | 42.8 s | 💥 NASA's asteroid crash left a crater as wide as the asteroid | ESA news (Nov 25) with a before/after picture; planetary defense. Longest of the three. |

Drafts: `assets/scripts/draft_20261206_224327.json` (sunset), `_224330`
(Tianwen-2), `_224334` (Hera). Their `review_notes` list the fact fixes and
picture choices.

New this time:

- **Pictures checked before rendering.** A dry run of `ImageFinder` (subject
  pool plus `candidates()` per scene, no downloads) and a sheet of Commons
  thumbnails showed every pick before the first render; bad ones went into
  `avoid_pictures` up front. Sunset and Tianwen-2 were right on the first render.
- **Subject chosen for its picture pool, not its Wikipedia title.** "Sunset"
  as the subject gave random sunsets (a kitesurfer, llamas, New Zealand);
  "Manhattan sunset" makes the hook, main point and ending New York skylines.
- **Three different kinds of topic**: a sky event viewers can check that day,
  fresh space news with a mystery, and space news with a strong picture.

Result: _fill in about 2 days after each goes public (views, average % viewed,
engaged views). Compare the three with each other and with the Geminids._

More lessons about pictures:

- A search word that is also a name finds people: "Dimorphos Hera" returned a
  portrait of a woman called Hera on the last scene of the Hera short, and the
  render had to be redone. Searches for names (missions, gods, ships) need two
  specific words, such as "Hera spacecraft design".
- "Juventas CubeSat" found a circus called Circus Juventas, and "Sunset Park"
  is a Brooklyn neighbourhood: check what the Commons titles actually show.
- Diagrams, renderings and "deployed" photos are skipped (`WEAK_TITLE_WORDS`;
  since 2026-12-07 always, not only after the first photo), so a scene that
  only has diagrams on Commons gets nothing and falls back to stock or the
  avatar. Give it a photo search.

## Changes on 2026-12-07 (compare the next shorts with the ones above)

- **Claude writes everything.** Gemini is off; topic, research, script and
  title are written and reviewed in a Claude Code session.
- **Topics:** only fun, surprising facts about things a big part of the world
  knows (CLAUDE.md step 1), each fact confirmed by two sources (`fact_check`).
- **Pictures:** Commons featured / quality photos come first, and diagrams,
  maps, charts and scans are never shown. Pictures may be loosely related
  as long as they are on topic and eye-catching.
- **Zoom:** a picture that stays on screen past the halfway cut of a scene
  keeps zooming in, instead of jumping back out and zooming in again.

## Attempt 3 (2026-12-07): sharks are older than trees

The first short under the changes above. Draft
`assets/scripts/draft_20261207_230554.json`, rendered to
`assets/final/short_20261207_230831.mp4` (38.7 s, 8 scenes, 113 words,
edge-tts Ava because ElevenLabs is still out of credits, no music, no avatar).

- **A fun fact, not news.** Evergreen and known worldwide: sharks (scales over
  420 million years old) predate the oldest fossil forest (about 390 million
  years old, Somerset cliffs, England). This tests whether a broad fun fact
  beats the space news that did best so far.
- **5-word hook**, "Sharks are older than trees.", also the on-screen title.
  The ending, "every forest on Earth is younger than one kind of fish", runs
  into it on replay; the last picture is a head-on great white, looping back
  to the opening white shark.
- **Pictures picked for fun:** featured shark photos, shark jaws, moss stalks
  in macro, foggy redwoods, a leopard shark in kelp, a T. rex skeleton. A dry
  run before rendering ruled out 12 Commons files (dead sharks, a dissection,
  visitors in frame); right on the first render.
- **9 facts in `fact_check`**, each with two sources.

Uploaded Dec 7 at 23:09 CET as private, scheduled to go public
**Thu Dec 10 at 18:00 CET** (17:00 UTC), video id `czAF3vDvFZI`
(https://youtube.com/shorts/czAF3vDvFZI), the day after the Hera short.

Result: _fill in about 2 days after it goes public (views, average % viewed,
engaged views); compare with the space-news shorts of Attempts 1 and 2._

## Next ideas, if this does not work

Most likely to matter first:

1. **Full-screen, moving first second.** `ImageFinder.render_clip` in
   `modules/images.py` puts landscape pictures in a box (`BOX_W`/`BOX_H`).
   For scene 1, try filling the frame (crop to 9:16) or opening on stock video,
   and a faster zoom.
2. **Even shorter: 20-30 s.** Lower `_pacing` in `modules/brain.py`, or cut to 5-6
   scenes. A short watched past 100% (replays) gets pushed hardest.
3. **One upload a day or less, never in batches.** Schedule each one with
   `publish_at` (see Attempt 1) instead of uploading several at once.
4. **Stay with space and Earth news.** Pick trends that are rising, especially
   with a date viewers care about (eclipses, launches, meteor showers).
5. **Add music.** Put royalty-free tracks in `assets/music/<mood>/` (YouTube
   Audio Library or Pixabay Music). The composer already ducks it under the voice.
6. **The voice.** The 3 best shorts used the ElevenLabs voice, but so did most
   of the worst; the last 3 (shipwreck, Roman concrete, tardigrade) used
   edge-tts Ava because the credits ran out. Probably not the cause, but worth
   one test once credits renew.
7. **Turn the avatar off, or keep it to one scene.** It plays over scenes with
   no picture and shows nothing about the topic.
8. **Wait for retention data before changing more.** Two days after upload,
   compare average % viewed: below ~50% means the first seconds or the length
   are the problem; above that with few views means the topic or title is.
