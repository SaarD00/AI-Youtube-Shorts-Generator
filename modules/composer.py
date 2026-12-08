import glob
import os
import random
from collections import Counter

import ffmpeg

from modules.captions import build_ass, fonts_dir

AUDIO_EXTENSIONS = (".mp3", ".wav", ".m4a", ".ogg")


def _env_float(name, default):
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


class Composer:
    def __init__(self, captions=True, music=True, sfx=False):
        self.temp_dir = os.path.join(os.getcwd(), "assets", "temp")
        self.final_dir = os.path.join(os.getcwd(), "assets", "final")
        self.avatar_path = os.path.join(os.getcwd(), "assets", "avatar", "avatars.mp4")
        self.music_dir = os.path.join(os.getcwd(), "assets", "music")
        self.sfx_dir = os.path.join(os.getcwd(), "assets", "sfx")

        os.makedirs(self.temp_dir, exist_ok=True)
        os.makedirs(self.final_dir, exist_ok=True)
        # All of these exist since FFmpeg 4.3, when xfade was added.
        self.transitions = ['fade', 'slideleft', 'slideup', 'smoothleft', 'wipeleft',
                            'circleopen', 'diagbr', 'diagtl']

        self.captions = captions
        self.music = music
        self.sfx = sfx
        self.music_volume = _env_float("MUSIC_VOLUME", 0.22)
        self.sfx_volume = _env_float("SFX_VOLUME", 0.35)

    def get_duration(self, filepath):
        try:
            probe = ffmpeg.probe(filepath)
            return float(probe['format']['duration'])
        except:
            return 0.0

    @staticmethod
    def _fitted(path, seconds):
        """
        `seconds` of a clip (looped if shorter) filling the 1080x1920 frame.
        force_original_aspect_ratio='increase' fills the 9:16 frame and lets
        the crop trim the overflow; a bare scale would squash any clip Pexels
        returns in a different aspect ratio.
        """
        return (
            ffmpeg.input(path, stream_loop=-1)
            .trim(duration=seconds)
            .setpts('PTS-STARTPTS')
            .filter('scale', 1080, 1920, force_original_aspect_ratio='increase')
            .filter('crop', 1080, 1920)
            .filter('setsar', 1)
            .filter('fps', fps=30, round='up')
        )

    def process_scene(self, scene, video_pair, is_avatar=False):
        """
        Combines Audio with Visuals.
        - If Avatar: Loop single video + CROP LOGO.
        - If Stock: Split duration 50/50 between Video A and Video B.
        """
        scene_id = scene['id']
        audio_path = scene['audio_path']
        total_duration = scene['duration']
        output_path = os.path.join(self.temp_dir, f"scene_{scene_id}.mp4")

        try:
            input_audio = ffmpeg.input(audio_path)

            if is_avatar:
                # --- AVATAR MODE (Single Loop + CROP) ---
                print(f"   ⚙️ Processing Scene {scene_id}: 🤖 Avatar Mode (Cropped)")
                
                video_stream = (
                    ffmpeg.input(video_pair[0], stream_loop=-1)
                    .trim(duration=total_duration + 0.5)
                    .setpts('PTS-STARTPTS')
                    
                    # ---------------------------------------------------------
                    # ✂️ LOGO REMOVAL CROP
                    # ---------------------------------------------------------
                    # Current setting: Removes 150px from BOTTOM.
                    .filter('crop', 'iw', 'ih-150', 0, 0) 
                    
                    # ---------------------------------------------------------
                    # 📏 RESIZE & CENTER
                    # ---------------------------------------------------------
                    .filter('scale', 1080, 1920, force_original_aspect_ratio='increase')
                    .filter('crop', 1080, 1920)
                    .filter('setsar', 1)
                    .filter('fps', fps=30, round='up')
                )
            else:
                # --- DUAL VIDEO MODE (50/50 Split) ---
                print(f"   ⚙️ Processing Scene {scene_id}: 🎞️ A/B Split Mode")
                path_a, path_b = video_pair
                if path_a == path_b:
                    # One clip for the whole scene plays straight through:
                    # restarting it halfway would jump a picture's zoom back out.
                    video_stream = self._fitted(path_a, total_duration + 0.5)
                else:
                    video_stream = ffmpeg.concat(self._fitted(path_a, total_duration / 2),
                                                 self._fitted(path_b, total_duration / 2 + 0.5),
                                                 v=1, a=0)

            if self.captions:
                video_stream = self._burn_captions(scene, video_stream)

            # Combine Video + Audio
            runner = ffmpeg.output(
                video_stream, 
                input_audio, 
                output_path, 
                vcodec='libx264', 
                acodec='aac', 
                pix_fmt='yuv420p',
                shortest=None
            )
            
            runner.run(overwrite_output=True, quiet=True)
            return output_path

        except ffmpeg.Error as e:
            print(f"❌ Render Fail Scene {scene_id}: {e.stderr.decode('utf8') if e.stderr else str(e)}")
            return None

    def _burn_captions(self, scene, video_stream):
        """
        Adds the scene's word-by-word captions (and the hook title on scene 1).
        """
        ass_path = os.path.join(self.temp_dir, f"captions_{scene['id']}.ass")
        build_ass(scene, ass_path, scene.get('hook_text', ''), scene.get('key_text', ''))
        # A relative, forward-slash path: an absolute Windows path's drive colon
        # would be read as a filter option separator.
        relative = os.path.relpath(ass_path).replace("\\", "/")
        options = {"fontsdir": fonts_dir()} if fonts_dir() else {}
        return video_stream.filter('subtitles', relative, **options)

    def render_all_scenes(self, script_data, video_pairs):
        """
        Iterates script, handles Avatar injection logic (TWICE), and renders individual scenes.
        """
        rendered_paths = []
        
        # 1. Randomly pick TWO distinct middle scenes for the Avatar
        # We pick from range [1, len-2] to avoid the Hook (0) and Outro (last)
        avatar_indices = []
        
        # Only inject if we have enough scenes (need at least 4 scenes to safely pick 2 middle ones)
        if len(script_data) >= 4 and os.path.exists(self.avatar_path):
            # Never over a real picture of the subject or the main point: those
            # are the scenes the viewer most needs to see.
            valid_range = [i for i in range(1, len(script_data) - 1)
                           if not script_data[i].get('picture') and not script_data[i].get('key_text')]
            
            # Pick 2 unique indices if possible, otherwise just 1
            count_to_pick = min(2, len(valid_range))
            avatar_indices = random.sample(valid_range, count_to_pick)
            
            # Sort them just for cleaner logging
            avatar_indices.sort()
            human_readable_indices = [i + 1 for i in avatar_indices]
            print(f"🎲 Avatar set for Scenes: {human_readable_indices}")

        # 2. Render Loop
        for i, scene in enumerate(script_data):
            current_pair = video_pairs[i] if i < len(video_pairs) else None
            is_avatar = False

            # Injection Logic: Check if current index is in our chosen list
            if i in avatar_indices:
                current_pair = (self.avatar_path, None)
                is_avatar = True
            elif current_pair is None:
                continue 

            output_path = self.process_scene(scene, current_pair, is_avatar)
            if output_path:
                rendered_paths.append(output_path)
        
        return rendered_paths

    def _pick_music(self, moods):
        """
        Picks a track for the video's dominant mood from assets/music/<mood>/,
        falling back to any track in assets/music. None if there is no music.
        """
        if not os.path.isdir(self.music_dir):
            return None
        mood = Counter(moods or []).most_common(1)[0][0] if moods else None
        search_dirs = ([os.path.join(self.music_dir, mood)] if mood else []) + [self.music_dir]
        for directory in search_dirs:
            tracks = [p for p in glob.glob(os.path.join(directory, "*"))
                      if p.lower().endswith(AUDIO_EXTENSIONS)]
            if tracks:
                return random.choice(tracks)
        # Nothing at the top level or in the mood folder: try any mood folder.
        tracks = [p for p in glob.glob(os.path.join(self.music_dir, "*", "*"))
                  if p.lower().endswith(AUDIO_EXTENSIONS)]
        return random.choice(tracks) if tracks else None

    def _whoosh(self):
        """
        A transition sound: one of the files in assets/sfx if there are any,
        otherwise a short filtered-noise whoosh synthesized on the spot.
        """
        own = [p for p in glob.glob(os.path.join(self.sfx_dir, "*"))
               if p.lower().endswith(AUDIO_EXTENSIONS)]
        if own:
            return own
        path = os.path.join(self.temp_dir, "whoosh.wav")
        if not os.path.exists(path):
            try:
                (
                    ffmpeg.input("anoisesrc=d=0.5:c=pink:r=44100:a=0.7", f="lavfi")
                    .filter("highpass", f=500)
                    .filter("lowpass", f=6000)
                    .filter("afade", t="in", d=0.22)
                    .filter("afade", t="out", st=0.22, d=0.28)
                    .output(path)
                    .run(overwrite_output=True, quiet=True)
                )
            except ffmpeg.Error:
                return []
        return [path]

    def _sound_design(self, voice, total_duration, transition_offsets, moods):
        """
        Layers background music (ducked under the voice) and, when sfx is on,
        a whoosh on every transition. Returns the voice untouched when neither is available.
        """
        track = self._pick_music(moods) if self.music else None
        whooshes = self._whoosh() if self.sfx and transition_offsets else []
        if not track and not whooshes:
            if self.music:
                print("   🎵 No music in assets/music — rendering voice only.")
            return voice

        layers = [voice]
        if track:
            print(f"   🎵 Music: {os.path.basename(track)}")
            # One copy of the voice is heard, the other only drives the ducking.
            split = voice.filter_multi_output("asplit", 2)
            layers = [split[0]]
            music = (
                ffmpeg.input(track, stream_loop=-1).audio
                .filter("atrim", duration=total_duration)
                .filter("asetpts", "PTS-STARTPTS")
                .filter("volume", self.music_volume)
                .filter("afade", t="in", d=0.8)
                .filter("afade", t="out", st=max(total_duration - 1.5, 0), d=1.5)
            )
            # Pulls the music down while the narrator speaks, back up in pauses.
            ducked = ffmpeg.filter([music, split[1]], "sidechaincompress",
                                   threshold=0.02, ratio=8, attack=20, release=400)
            layers.append(ducked)

        # Each sound file is read once and split, one copy per transition that
        # uses it: ffmpeg-python merges identical inputs into a single node.
        assigned = {}
        for offset in transition_offsets:
            assigned.setdefault(random.choice(whooshes), []).append(offset)
        for path, offsets in assigned.items():
            sound = ffmpeg.input(path).audio.filter("volume", self.sfx_volume)
            copies = sound.filter_multi_output("asplit", len(offsets)) if len(offsets) > 1 else None
            for k, offset in enumerate(offsets):
                delay = int(max(offset - 0.15, 0) * 1000)
                source = copies[k] if copies is not None else sound
                layers.append(source.filter("adelay", f"{delay}|{delay}"))

        # normalize=0 keeps the voice at full volume instead of dividing every
        # layer by the number of inputs (needs FFmpeg 5+; the caller falls back).
        return ffmpeg.filter(layers, "amix", inputs=len(layers), duration="first",
                             dropout_transition=0, normalize=0)

    def concatenate_with_transitions(self, video_paths, output_filename="final_short.mp4", moods=None):
        """
        Stitches rendered scenes together.
        INCLUDES FIXES FOR: Windows 0x80004005 Error & Playback Issues.
        """
        print("🎬 Stitching final video...")
        output_path = os.path.join(self.final_dir, output_filename)
        
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except OSError:
                print("⚠️ Warning: Could not delete old file. It might be open in a player.")

        if not video_paths:
            return None

        input1 = ffmpeg.input(video_paths[0])
        v_stream = input1.video
        a_stream = input1.audio
        
        current_dur = self.get_duration(video_paths[0])
        offsets = []

        for i in range(1, len(video_paths)):
            next_clip = ffmpeg.input(video_paths[i])
            next_dur = self.get_duration(video_paths[i])
            
            trans_dur = 0.5
            offset = current_dur - trans_dur
            offsets.append(offset)
            
            effect = random.choice(self.transitions)
            print(f"   ✨ Transition {i}: '{effect}' at {offset:.2f}s")

            v_stream = ffmpeg.filter(
                [v_stream, next_clip.video], 
                'xfade', 
                transition=effect, 
                duration=trans_dur, 
                offset=offset
            )
            
            a_stream = ffmpeg.filter(
                [a_stream, next_clip.audio], 
                'acrossfade', 
                d=trans_dur
            )
            
            current_dur = (current_dur + next_dur) - trans_dur

        attempts = []
        if self.music or self.sfx:
            attempts.append(("with music/SFX",
                             self._sound_design(a_stream, current_dur, offsets, moods)))
        attempts.append(("voice only", a_stream))

        for label, audio in attempts:
            try:
                runner = ffmpeg.output(
                    v_stream, 
                    audio, 
                    output_path, 
                    vcodec='libx264',   # Standard H.264 video
                    acodec='aac',       # Standard AAC audio
                    pix_fmt='yuv420p',  # 🔥 FIX 1: Windows compatibility
                    movflags='faststart', # 🔥 FIX 2: Corruption fix
                    preset='medium' 
                )
                runner.run(overwrite_output=True, quiet=True)
                print(f"✅ FINAL VIDEO SAVED: {output_path}")
                return output_path

            except Exception as e:
                # ffmpeg.Error for a failed render; ValueError when ffmpeg-python
                # cannot even build the graph. Either way, fall back to voice only.
                stderr = getattr(e, "stderr", None)
                error_log = stderr.decode('utf8', 'replace') if stderr else str(e)
                print(f"❌ Stitching Error ({label}): {error_log[-1500:]}")
                if label != "voice only":
                    print("   ↩️ Retrying without music/SFX...")

        return None
