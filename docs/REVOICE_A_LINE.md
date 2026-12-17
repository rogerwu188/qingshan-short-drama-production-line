# Re-voicing one line of a finished episode

For a maintainer, by hand, when one line is in the wrong voice or accent and the picture is fine. It costs no credits.
The line's stages never call it. It needs about 8 GB of free memory, so use a Mac or a PC, not a small box.

Do not use voice conversion on the wrong take: it changes the timbre and keeps the wrong accent. Speak the line anew.

1. Set up once: `python3.11 -m venv ~/revoice && ~/revoice/bin/pip install chatterbox-tts onnxruntime numpy`.
   ffmpeg must be on the path. Chatterbox speaks English; for another language use a model that speaks it and go to step 4.
2. Find the character's own locked recording: `voice/references/<name>/VOICE-<name>-portable-v1.wav`. A customer's own
   recording (a ROAN host) may be used only inside that customer's order; delete the takes when the order is done.
3. Make takes, best match first:
   `~/revoice/bin/python tools/maintainer/revoice_line.py speak --reference VOICE-jo-portable-v1.wav --text "I was upstairs at ten." --out takes/`
   `own_voice` above 0.6 is good. Listen for the accent yourself: the score measures the person, not the accent.
   Choose a take whose length is within about 0.3 s of the old line, so the lips still fit.
4. Put it in. All times are seconds in the film:
   `python3 tools/maintainer/revoice_line.py place --film E03_final.mp4 --stem assembly/E03_bgm_stem_timeline.wav --music-only 29 33 --take takes/take_03.wav --at 58.55 --window 58.36 62.1 --old-line 58.65 61.85 --tone 57.9 58.3 --out E03_v2.mp4`
   `--tone` is a quiet moment in the same room just before or after. Without music in that stretch, leave out `--stem`
   and `--music-only`. For a pause inside the line, place the two halves in two runs with `--take-from` and `--take-to`.
5. Check the new file: lips on the words, loudness next to the neighbours, no old words left, the music unbroken.
   Keep the old film; the new one is a new version and needs its own final review and receipt.
