# Changelog

## [1.1.231] - 2026-12-10

### Fixed
- La configuración del portal de UMG en el repo apuntaba a la API anterior, que ya no responde; ahora reescribe a la API de producción vigente, igual que el portal publicado.
- El template del portal vuelve a coincidir con lo publicado: recupera el aviso de «corrección sin publicar» que ya estaba en producción y conserva la pestaña «MúsicaNuestra Lyrics». El build de esta versión es idéntico, byte a byte, a la página en vivo.

## [1.1.230] - 2026-12-10

### Added
- Canal «MúsicaNuestra» para campañas de lyric videos: se elige al crear la campaña o desde su configuración, y sus entregas se publican en el portal de UMG Argentina con la categoría «MúsicaNuestra Lyrics», en su propia pestaña. Volver a publicar una entrega ya enviada le asigna la categoría del canal de su campaña.

## [1.1.229] - 2026-12-09

### Added
- «Música Nuestra»: cuatro looks de letra para la campaña MusicaNuestra de UMG Argentina, uno por género (Folklore, Zamba, Cumbia y Cuarteto), sólo con las tres fuentes habilitadas por el cliente (Montserrat, Oswald Bold y Barlow Condensed). La letra se arma palabra por palabra en un bloque grande y centrado, con la palabra clave en el color del género sobre un trazo pintado; cada género tiene su paleta, su entrada y su salida. Se eligen en el wizard, el editor y los grupos de campaña, y las variantes automáticas nunca les cambian fuentes ni colores.
- La miniatura de estos looks pone el título grande en Barlow Condensed itálica sobre el trazo pintado y el artista chico arriba; la placa de inicio del video usa las mismas fuentes.

## [1.1.228] - 2026-12-04

- La oferta del piloto de Genly Studio aclara en los tres idiomas que incluye 5 canciones y 20 archivos, con un Canvas de Spotify por canción, a USD 25 por canción.

## [1.1.227] - 2026-12-03

- Genly Platform y Studio tienen páginas públicas en tres idiomas, con una guía de sincronización y una demo original descargable.
- Los sellos pueden revisar y enviar su consulta desde la web. Las consultas confirmadas y las activaciones de Platform se miden por separado.

## [1.1.226] - 2026-12-01

### Changed
- Campaign songs without lyrics in the sheet can take their text from LRCLIB under a new gate: the public lyric is used only when its duration is within 5 s of the upload and its words are within 35 % (word edit distance) of what the audio transcription heard; otherwise the audio transcription stays. Validated on 60 unseen approved songs: text errors 12.0 → 10.0 per 100 approved words. Still behind `CAMPAIGN_LRCLIB_CANDIDATE_ENABLED` (off by default); thresholds tunable with `LRCLIB_GATE_MAX_EDIT_RATIO` and `LRCLIB_GATE_MAX_DURATION_DELTA_S`.

## [1.1.224] - 2026-11-26

### Changed
- Lyric-look title cards are 50 % larger and set the song right under the artist, laid out by the letters' real height so display faces no longer leave a line of air between them.

## [1.1.223] - 2026-11-26

### Changed
- Videos without a lyric look no longer get the generic cover. The thumbnail is set as a poster in the video's own font, and the opening title card leads with the song title in capitals and the artist below it in spaced capitals, in the video's font instead of Montserrat ExtraBold. The wizard's title preview mirrors it.
## [1.1.222] - 2026-11-26

### Fixed
- The editor's lyric preview uses the same recovered word timing as the render for word-by-word looks and karaoke, so edited lines no longer preview words late that the final video shows on time.
- Lines whose word timing no longer spells their text (a word was changed in the editor) take their timing from the original transcription instead of an even split.

## [1.1.221] - 2026-11-25

### Fixed
- Word-by-word looks and karaoke take word timing from the original transcription when an edited line has none and forced alignment cannot provide it. Words are matched to the line by text, and edited words are interpolated between their neighbours.

## [1.1.220] - 2026-11-25

### Fixed
- Word-by-word looks and karaoke recover forced-alignment timing for edited lines further down the song. Lines that already had word timing no longer stall the matching, so later lines stop falling back to an even split that showed words up to 1.3 s after they were sung.

## [1.1.219] - 2026-11-25

### Added
- Three word-synced lyric looks in Oswald with the key word in green Knewave: Escalera (each word typed letter by letter down a staircase, then the letters burst apart), Una por una (only the sung word, huge and centered) and Ventana (the last two sung words, the older one dimming).

### Fixed
- Look posters and the title-card preview use the look's display face and accent for the artist and its main face for the song, matching the render.

## [1.1.218] - 2026-11-25

### Fixed
- Prioritize three visibly distinct comparisons, show their audio range, and let reviewers jump straight to the editable lyric when either version needs work.

## [1.1.217] - 2026-11-24

### Added
- Opt-in blind A/B review for bounded, revision-matched lyric proposals. Compare both versions on the same audio and native subtitle preview, record the reviewer's choice, then apply a selected proposal explicitly.

## [1.1.216] - 2026-11-24

### Fixed
- Preserve timed vocal evidence when an independent language retry returns an extreme decoder loop.
- Prioritize caption boundaries that cross verified consecutive lines of an operator or workbook lyric reference, including partial references.

## [1.1.215] - 2026-11-23

### Fixed
- In new transcriptions with `VOICE_END_TIMING_MODE` set to `observe` or `apply`, request the vocal stem once (same R2 cache key, no second Demucs run) before the rule runs, so line ends follow the voice instead of the fixed hold. If separation fails the transcription continues with the hold and the report says `stem_unavailable_after_attempt`. Costs one Demucs run (about 1-3 minutes, a few cents) only when the stem was not already cached.

## [1.1.214] - 2026-11-23

### Fixed
- Keep structural lyric observations in the stored final-render review.
- Recompute final-render QC once when background analysis updates only transcription quality during inspection. A different render, revision or operator decision still invalidates the report.

## [1.1.213] - 2026-11-23

### Added
- Report reused word timestamps, duplicate lyric captions and possible unrelated text during transcription and delivery review. The editor links each observation to the corresponding audio in the analyzed revision.
- Add a read-only replay against verified UMG cuts and campaign snapshots.

## [1.1.212] - 2026-11-22

### Fixed
- Release document locks before composing a text preview and on unchanged or rejected campaign design saves so simultaneous editor saves/proposal adoption cannot deadlock the API; preserve conservative handling of aligned words outside their line window across every animated look.
- Preserve lyric occurrences and independent text/timing corrections during concurrent editor saves: collision-free internal keys, base-aware matching for duplicated or missing legacy IDs, atomic timing intervals and conservative handling of ambiguous identities. Reconciliation retains typing made while a quality proposal is pending, including after a failed or lost response, and matches a uniquely identified inserted line after a committed save response is lost.
- Persist intentional deletion of the final legacy line and recover versioned empty drafts without treating an evicted editor store as a deletion. Never replay a stale empty draft without its base over newly saved remote rows. Keep Space playback working from campaign navigation rows.
- Keep editor snapshots in chronological order without deleting rows or repairing operator timings. Bound manual start edits inside the audio; move absolute word clocks with a line and invalidate incompatible word timing after trims while retaining optional repeat-timing suggestions.
- Restore native text preview with Auto variant settings, share the editor's 5,000-line limit, and synthesize safe word timings for malformed metadata without moving known out-of-window alignment to the line start. Existing authentication, exact approval snapshots, immutable history, CAS and quota guards remain enforced.

## [1.1.210] - 2026-11-21

### Added
- Warn in Revisión rápida when a song's timing as a whole is not reliable ("El timing de esta canción no es confiable: revisala completa") (the review payload carries the most suspicious lines first; the editor does not highlight them yet). It combines five signals already stored (median word score, singing without a line on screen, stretched words, whisper-1 witness words outside every line, agreement with the Gemini control transcript); cross-validated on 220 approved UMG songs: AUC 0.75, 16 % of songs flagged, precision 0.34, recall 0.39 (32 bad songs). Priority only: it never blocks approval.
- `SONG_TIMING_TRUST_MODE=observe|shadow|apply|off` (default `observe`): the transcription worker stores the verdict in `transcription_quality.song_timing_trust`; `shadow` also re-aligns an unreliable song against attested official lyrics and records what would move; `apply` copies that timing (text untouched). Measured with audio on 30 songs, re-alignment did not fix the badly placed lines of the bad songs (1 of 8 measurable applied, 0 lines fixed), so `apply` is not recommended. Details in `docs/SONG_TIMING_TRUST_2026-11-20.md`.

## [1.1.209] - 2026-11-20

### Added
- `VOICE_END_TIMING_MODE=off|observe|apply` (default `off`): end each line where the voice ends, measured on the cached `mdx_extra` vocal stem (energy 250-4000 Hz, 10 ms step; anchor = p75 of the last 0.3 s of the last word; release when energy stays under 0.35 x anchor for more than 0.10 s; end = release + 0.20 s; floor = last word, cap = next line start - 0.05 s and last word + 4 s; no stem or inaudible anchor keeps the current 0.5 s hold). The ~25 ms late stem clock is corrected. Offline on 71 approved Argentina songs (40-song holdout, frozen parameters): lines within 0.3 s of the operator's end 63% -> ~79%, lines the operator lengthened 43% -> 70%, early cuts 10% -> 5%; `STABLE_PITCH_TAIL_ENABLED=1` reaches 65% and `VOCAL_CONTINUITY_MODE=apply` 64%. Only moves `end`, never text, words or locked lines. `observe` records per-line evidence (`transcription_quality.voice_end_timing`, `/reanchor` response and audit `voice_end`) without changing times. Runs at upload (after display segmentation) and in "Re-sincronizar" (after `REANCHOR_HOLD_MODE`, only on lines that re-anchor re-timed).
- With `apply`, this rule is the single owner of the line end: `VOCAL_CONTINUITY_MODE` and `STABLE_PITCH_TAIL_ENABLED` are skipped (reported as `superseded_by_voice_end_timing`). Part of `runtime_timing_config` fleet parity: it must be loaded as a SHARED variable in all 6 Railway services before deploy.
- `scripts/backtest_voice_end_timing.py`: read-only backtest of the rule against approved versions over a list of jobs.

## [1.1.208] - 2026-11-20

### Added
- Let a campaign reviewer re-transcribe a song from its audio in a chosen language (Spanish, English, Portuguese, French, Italian, German) from the editor's language alerts or the Tools menu. The current text stays in the version history ("Antes de volver a transcribir"), the previous pre-human machine snapshot, evidence and quality verdict are archived in the new append-only `editor_retranscriptions` table, and the new lyrics arrive as a new revision for review. No editor version or correction observation is deleted. The forced language reaches WhisperX and every post-pass, a mixed audio reference no longer demotes it to auto-detection, and a previous language attestation does not carry over to the new text.
- Refuse the request with "Genly se está actualizando, probá en unos minutos" while any worker serving the target queue runs different backend code, and return any attempt that ends without a result (failure, reaper timeout, a worker on older code discarding it) to review with the previous text intact.

## [1.1.207] - 2026-11-20

### Fixed
- Flag lyrics written in a language that is not sung. When WhisperX guesses the wrong language from an intro it translates verses instead of transcribing them ("Gran Ídolo De Asia", Gilda "Rompo Las Cadenas": Spanish verses delivered in English or Japanese), and the output passed as a bilingual song with no alert. Every transcription now asks Gemini, in parallel and without requesting lyrics, which languages are sung (`transcription_quality.language_probe`, ~US$0.01 per song, retried on Vertex 429). Two or more delivered lines confidently written in a language the probe did not hear, or in a non-Latin script, raise the existing language-conflict review with those lines highlighted. Bilingual songs, unavailable probes and unclassifiable languages abstain; nothing is forced or rewritten. The probe survives edits and quality replays, and the gate recomputes it from persisted data. A truncated probe answer (unparseable JSON or a non-STOP finish such as MAX_TOKENS) is kept as `status=incomplete` and never gates: a language missing from a cut-off list is not evidence of absence. `SUNG_LANGUAGE_PROBE_ENABLED=0` turns it off.

## [1.1.206] - 2026-11-20

### Added
- Warn in Revisión rápida when a line is out of sync with the voice: it appears before the singing starts, stays on screen without voice, enters late, or leaves before the last word ends. Times come from the stored forced-alignment words and the whole-song WhisperX words; the whisper-1 witness only confirms. Each warning moves the line start or end to the measured time with one click, never past the neighbouring line, never touching text or line breaks, and is skipped if the line was moved by hand after the server saw it. Nothing changes timing on its own. `LYRIC_REVIEW_TIMING_MODE=observe` (default) shows them as suggestions; `enforce` marks the witness-confirmed ones as `required` (priority, listed first; like the rest of Revisión rápida they never block approval); `off` disables them. Measured on 201 UMG songs: 20 % of client timing points flagged near the cited time (3 % by chance), 0.21 warnings per accepted song. Replaces the disconnected whisper-1 `_rule_timing`. Details in `docs/LYRIC_TIMING_REVIEW_2026-11-18.md`; offline measurement in `scripts/measure_lyric_timing_review.py`.
- Check AI backgrounds for what UMG rejected in its September–November change requests: guns and knives, blood or raw meat, human body parts without a face, burned-in overlays such as a "16:9" label, and black letterbox bars. Weapons, gore, body parts and overlays use a separate, capped Vision call (at most 8 frames per background) that leaves the existing people/brand/anatomy request untouched; letterbox bars are measured without AI from the effective aspect ratio of the picture. Any error, timeout or quota response from the new call counts as "not evaluated" and never fails a job. `BACKGROUND_EXTENDED_QC_MODE` defaults to `observe` (findings are recorded, nothing is rejected); `enforce` sends the categories in `BACKGROUND_EXTENDED_QC_ENFORCE` (default `weapon,gore,overlay,letterbox`) through the existing regenerate-once → safe-gradient recovery before the final render, with letterbox rejected before any Vision call is paid; `off` disables it.
- Show background findings in the delivery review before publishing: what the validator observed on the current background and its scene clips (weapon, gore, body parts, people, malformed anatomy, brand, overlay, letterbox) plus a letterbox scan of the encoded video, as "review" items with a "Revisado" action and two new checks. `DELIVERY_QC_BACKGROUND_MODE` defaults to `observe` (never blocks); `enforce` requires a reviewer to acknowledge them before an UMG publication; `off` hides them.
- Summarize, before a lyric video reaches the UMG portal, the lines nobody played in the editor (from the existing `editor_audio_played` telemetry: a line counts as heard when at least half of it played, by anyone, before publishing; lines are only listed when that telemetry is complete for the song: when the server heartbeat says someone listened but their played ranges never arrived, or nothing played, the summary says listening data is unavailable instead of claiming nobody listened) and the Quick Review points still pending from high-precision sources: the official lyrics, two ears agreeing, and the portal style rules (final period, unpaired ¿?, missing accents including voseo). Every publication path computes it: single publish from the video page and from Cambios, "confirm publication", and campaign sends (one confirmation for the whole send, with the count per song). No schema change.
- `PUBLISH_REVIEW_SUMMARY=observe` (default) computes the summary and records it in the local audit log (`delivery.publish_review`: who, unheard lines, pending warnings) without showing anything. `prompt` shows it and requires one click on "Publicar igual", which resends the token of the summary seen and is recorded the same way. `off` skips it. It never blocks hard: a failure to compute it publishes and records `unavailable`. Art Tracks are excluded.
- `scripts/report_listening_coverage.py` now shares its coverage math with the publication summary (`listening_coverage.py`).
- `REANCHOR_HOLD_MODE=off|observe|apply` (default `off`): editor re-anchoring ("Re-sincronizar", pasted official lyrics) can apply the same reading hold as upload (`lead_in.apply_hold`, i.e. the fleet's `LYRIC_HOLD_S`/`LYRIC_MIN_GAP_MS`); re-anchored lines currently vanish on the last phoneme. Only extends, only lines this re-anchor re-timed that end on their last word, never locked lines. `observe` reports the would-be changes in the response and the audit log without touching segments. Offline bank (201 UMG songs): extend-the-end requests within 0.5 s of the accepted end go from 8 to 17 of 112, 32 move closer, 1 of 41 shorten requests is lengthened; 12.3% of accepted Argentina lines (+0.39 s mean, max +0.5) and 1.3% of Chile lines change.
- `docs/UMG_AR_CRITERIO_FORMA_TIMING_2026-11-19.md`: Argentina's form/timing criterion measured on its change requests, what the pipeline contradicts, and a draft question for the client.

### Fixed
- Keep Argentine voseo in Revisión rápida (Argentina portal only): when the machine normalised "querés", "vení", "anotate", "No te quedés" or "Te llevás" to tú, propose the vos form with one click. Marked as priority (`required`, listed first; like the rest of Revisión rápida it never blocks approval) when two independent ears (witness, Gemini, official lyrics) wrote the vos form, or one did and the song already uses voseo in another line; a suggestion with a single ear or with only the song's own voseo. Ears are now compared with accents, so "llevas"/"llevás" is no longer invisible. Songs that really use tú (ballads, folklore, foreign artists) are left alone without evidence, official lyrics in tú win, forms that are also other words ("ven", "mira", "ganas") need an ear, and an ear that matches the voseo point is merged into it instead of showing a second card. Chile and portal-less UMG deliveries are never touched.
- Add `scripts/measure_umg_voseo_bank.py`, an offline measurement of the voseo rule over exported UMG requests, delivered and final lyrics.

## [1.1.205] - 2026-11-20

### Fixed
- Make the campaign lyric highlight follow audio playback instead of staying on the manually selected line. Keep the text edit target and caret stable; restore the selected-line highlight when playback pauses or ends. Preserve the existing audio follow, playing indicator, reordering and deletion controls.

## [1.1.195] - 2026-11-20

### CI / automation
- Report unverified smoke-session revocation on authentication or cleanup errors; never revoke another session. Require the exact staging release and fleet runtime parity before authenticated reads. This automation correction retains application version 1.1.195.

### Fixed
- Keep the authenticated staging campaign-access smoke read-only: inspect only the dedicated administrator’s own permission panel and close its login session. Never create reviewers in customer workspaces or grant access to real campaigns; exercise permission writes only in isolated tests.

## [1.1.194] - 2026-11-20

### Added
- Administrators can grant and revoke lyric campaign review access for existing users from Gestión de usuarios, with searchable campaigns, inherited-access explanations, revocation confirmation, audit records and stale-change protection. Existing campaign feature scopes remain enforced.
- Authenticated staging smoke verifies grants, reviewer visibility, revocation and CORS using a disposable account.

## [1.1.193] - 2026-11-20

### Fixed
- Insert campaign lyric lines immediately below the selected occurrence, including adjacent or overlapping phrases. Add row deletion and mouse, touch and keyboard reordering with immediate persistence and Undo; preserve neighbouring timings and flag the placed line for timing review.
- Render the campaign editor's text preview with browser libass, the final video's shared ASS composer, bundled font files and output dimensions. Keep line breaks stable when the panel resizes, discard stale preview responses and expose retry on failure.

## [1.1.192] - 2026-11-19

### Fixed
- Show complete lyric text in the timeline sidebar with matching row heights. Allow stable inline edits from sidebar and timeline; Enter flushes autosave and returns keyboard focus, while Space toggles playback outside text fields and preserves Sync mode. Keep editing stationary and preserve reconciled remote corrections. Cover long songs during playback: anchor the input outside scrollports, reserve the undo toolbar before typing, and keep playing-row text metrics stable; preserve interaction blocking for approval/restoration and keyboard focus when closing the field.
- Expose single-line deletion on both surfaces and add exact-time insertion through the sidebar or timeline context menu, preserving existing rows and minting new identities. Reject occupied intervals instead of silently moving existing lyrics.

### Added
- Resize the lyric sidebar by dragging its divider or using the keyboard, with responsive bounds and double-click reset.
- Offer optional text and duration corrections for later matching phrases. Keep each occurrence onset, require explicit timing selection, and revalidate source/target snapshots, audio bounds and collisions before applying. Text similarity proposes candidates; it does not assert acoustic equivalence.

## [1.1.181] - 2026-11-18

### Fixed
- Keep the UMG artist/title catalog to the spellings the client asked for. Remove the accents and articles added as "official spelling" that UMG had been accepting without them (Babasonicos, Tan Bionica, Fito Paez, Leon Gieco, Andres Calamaro, Myriam Hernandez, Victor Jara, Cacho Castaña and others, "Abuelos De La Nada", "Cancion Para Mi Muerte"). They renamed artists the client never asked to change and blocked republishing videos already rendered with the accepted spelling. Client-requested corrections (Charly García, Serú Girán, Los Enanitos Verdes and the song-specific fixes) and corrections learned from new client requests are unchanged.
## [1.1.180] - 2026-11-18

### Fixed
- Unblock campaign approval for legacy documents with duplicate or missing line identities by attesting collision-safe occurrences from the exact persisted snapshot. Keep stored IDs, lyrics, timings and approved versions intact; preserve stale-revision and full ordered-list checks.
- Align Unicode identity normalization across Python and JavaScript and explain identity-related approval errors without exposing raw JSON.

## [1.1.178] - 2026-11-18

### Fixed
- Restore a single live lyric preview beside campaign editing, selecting paused lines by identity, preserving unconfirmed-text masking and following existing audio playback. Keep read-only touch scrolling, bounded detail scrolling and native disclosure keyboard actions.
- Start quality proposals collapsed; keep stale/expired warnings and a local hide action accessible outside the disclosure. Prevent applying outdated proposals and announce in-flight decisions once.
- Make lyric-review suggestions advisory across campaigns, individual jobs and re-renders, including missing-text and portal-style suggestions. Preserve snapshot, revision, language and structural approval controls. Legacy `LYRIC_REVIEW_MODE=enforce` now behaves as `observe`; `LYRIC_REVIEW_ENFORCE_TENANTS` no longer enables blocking. Deploy compatible API and frontend before verifying approval.

## [1.1.176] - 2026-11-18

### Fixed
- Measure the client change-request cohort by the Universal portal (Argentina/Chile) where a lyric video was published, not by the publishing account. Lyric campaigns published by internal accounts (221 November deliveries and their requests) were excluded, so the panel under-reported the request rate. Art Tracks stay out of the lyric rate.
- Write UMG artist and song titles the way the client asked before anything is drawn or published: a versioned catalog (accents, "Los Enanitos Verdes", song corrections such as "Tuyu", "¿Dónde Estarás?" or "Coti Ft. Enrique Iglesias") plus every artist/title correction applied to a UMG video, reused for the artist's following songs. Names are normalized when campaigns are registered and before every render; a video rendered with a different name is held back from the portal (single and campaign sends) with the expected name, until it is corrected and re-rendered. `UMG_METADATA_GATE=observe|off` relaxes the hold.
- Apply a per-portal UMG style profile in Revisión rápida: a final period, a question mark without its pair and unambiguous missing accents are required points with a one-click fix; exclamations follow the portal (Argentina without marks, Chile with ¡!); Argentina parentheses are suggested. Required style points now also block a change-request re-render, where already-reported periods and marks used to come back. Jobs outside UMG are unaffected.
- Verify every point of a client change request against the approved lyrics before closing it, on every close path (manual close and confirm-publication in Cambios, publishing the reviewed cut, manual close and bulk send in Campaigns). Text must be present at the cited time (a phrase fixed in another repetition of the chorus no longer counts), "says X" must be gone, explicit "Desde X hasta Y" intervals and prose timing must have moved the line towards what was asked, artist/title must match with accents, and requested punctuation must be removed. Each failing point blocks the close unless the operator writes an internal justification for that point; justifications are stored in the local audit log and never shown to the client. Publications keep going and leave a request with unjustified failing points open. Background and free-prose points stay as manual checks. `CHANGE_REQUEST_CLOSE_VERIFICATION=0` restores the previous behaviour.
- Flag a request that repeats a point (same cited time or text) of an already closed request on the same delivery as a recurrence in Cambios and Campaigns.
- Propose the same correction on the other repetitions of a corrected line when a change request is analysed: each identical repetition becomes its own operation, never auto-applied, and can be unticked. Operator adjustments of the requested line follow to its repetitions.
- List each repetition with its time in the editor's "apply to all repetitions" prompt so one can be left out.
- Add `scripts/backtest_change_request_verification.py`, an offline backtest of the verification over exported requests and editor versions.

## [1.1.175] - 2026-11-18

### Added
- Add a staging full-song Genly model pilot: authenticated editor requests, leased local Mac inference, private source-bound candidate storage and manual adoption through existing editor suggestions. Preserve approved songs, human edits and stale revisions.
- Add reproducible historical-correction corpus preparation, CPU edit-risk training, measured local LoRA experiments and serial MLX recognition/CTC alignment. Use corroborated word edits and verified vocal continuity; keep uncertain hypotheses for review instead of replacing line timing wholesale. No paid inference or external GPU is required.

## [1.1.174] - 2026-11-18

### Fixed
- Speed up campaign navigation with grouped summary counts, bounded job projections, shared review activity reads, and on-demand review and delivery details. Keep publication freshness, reviewer provenance and tenant permissions intact.
- Coalesce campaign refresh requests and avoid polling unchanged reports while navigating between campaign stages.

## [1.1.173] - 2026-11-17

### Fixed
- Restore click-to-play in lyric review and follow the playing line without changing the editing selection or text focus. Keep playback controls visible below the app header.
- Show compact horizontal time ranges, separate playback from selection, respect the marked filter during previous/next navigation and expose stale/failed phrase analysis in a compact disclosure.
- Correct timestamp rounding at minute boundaries and the active navigation item during lyric review.

## [1.1.172] - 2026-11-17

### Added
- Add tenant-scoped team coordination with persistent bulk song/campaign assignments, operator task lists, priorities, due dates, notes, blockers and progress derived from the existing review pipeline. Administrators can grant coordination without granting platform administration. Concurrent assignment conflicts roll back the entire batch.

## [1.1.171] - 2026-11-17

### Fixed
- Reject clearly malformed human anatomy in generated backgrounds even in observation mode, while retaining normal people and ambiguous or naturally occluded anatomy. Validate before encoding and scan every scene so observation shortcuts cannot publish a detected defect. Retry or replace rejected generated backgrounds using the existing recovery path.

### Added
### Added
- Streamline admin user creation with searchable workspaces and selectable lyric campaigns, granting cross-workspace review access in the same transaction.

## [1.1.170] - 2026-11-17

### Fixed
- Parse explicit metadata corrections phrased as “Corregir título a: …” or “Corregir artista a: …” as applicable change-request operations instead of sending them to manual review.

## [1.1.169] - 2026-11-15

### Added
- Measure Universal lyric and timing correction rate by first publication with a complete 30-day follow-up cohort. Show the numerator, denominator, separate structure/repetition categories and deliveries whose publication date cannot be reconstructed.

## [1.1.168] - 2026-11-13

### Added
- Integrate Universal change-request automation, full-audio review, render-bound Delivery QC and recorded reviewer decisions. New behaviors remain flag-gated for staged rollout.

## [1.1.167] - 2026-11-11

### Changed
- Compose YouTube thumbnails of lyric-look jobs as a poster in the video's effective look typography (font, palette and accent from the resolved variant): keyword layout for Cine, stacked equal-width rows for Bloque, title on a ring for Arco, glowing script for Romántico/handwritten looks, and a big title with an accented key word and tracked artist for the rest. Long titles wrap and shrink, qualifiers such as "(En Vivo)" become a subtitle, and the text block always stays inside the frame. Jobs without a look keep the current title card; text no poster font can draw (e.g. CJK) and any poster failure fall back to it too. `THUMBNAIL_LOOK_POSTER=0` restores the previous thumbnail for every job.

## [1.1.166] - 2026-11-10

### Fixed
- Stop editor cleanup after approval or navigation from creating empty local drafts. Preserve genuine unsaved edits and intentional deletions.
- Make draft recovery compact and readable, keep actions visible, archive the local copy before opening the saved version, and require explicit confirmation before restoring an empty draft.
- Show line start/end times in review and give lyric editing more space alongside the preview.

## [1.1.165] - 2026-11-06

### Fixed
- Recover the selected UMG request’s publication status without a client-side reference error. Confirm an already-published corrected video even when its change request stays open, keep manual review available, and label publication separately from request closure.

## [1.1.164] - 2026-11-06

### Fixed
- Allow corrections to existing campaign videos when the final-review backlog is full, while retaining human approval, campaign status, and simultaneous-render limits. New video generation keeps the review backlog limit.
- Show all campaigns by default and distinguish product and status filters. Add a client change-request view with song names, request text, and direct resolution links, including delivered campaigns.
- Label post-render approval as “Aprobar cambios y generar video” to explain the next step.

## [1.1.163] - 2026-11-06

### Added
- Add Golpe, Recorte, Díptico, Diario, Nube and Puntada lyric looks with their real typography, synchronized word animation and source video backgrounds. Include selector previews and horizontal/vertical rendering; keep Puntada lines compact.

### Fixed
- Render larger thumbnail titles with the selected lyric look typography and readable title colors.

## [1.1.162] - 2026-11-04

### Fixed
- Add “Clásico — letra simple” to the campaign batch look selector and review summary. Treat the classic renderer as an explicit selection so operators can review and generate a classic-only batch while keeping balanced photo/video and effect quotas.
- Clear previous pack look variants when applying a classic batch, and preserve the existing reviewed-confirmation and ready-song generation checks.

## [1.1.161] - 2026-11-04

### Fixed

- Empty lyric drafts now explain how to recover text, expose version history
  directly and disable approval until text exists. The quick-review panel no
  longer presents missing text as ready to approve; a clear issue queue only
  means there are no pending observations, not that the transcript is correct.

## [1.1.160] - 2026-11-04

### Added

- Staging-only vocal endpoint correction for fresh transcriptions. Follow the
  clock-verified vocal stem, require periodic evidence inside each extension,
  preserve locked/approved lines and provider word clocks, and persist the
  adjustment before the final quality verdict and immutable editor snapshot.
  `VOCAL_CONTINUITY_MODE=apply` enables the pilot in staging; production and
  unknown environments decline application. Default remains `off`.


## [1.1.159] - 2026-11-03

### Added

- Edit background prompts for selected campaign songs with a shared direction,
  individual backgrounds and calendar-order distribution. Review the complete prompts
  before saving; preserve typography, motion, effects, source assignments and
  pinned designs. Reuse revision checks, audit history and undo without starting
  generation or enabling multi-scene mode. Fixed-photo songs keep their assigned
  overlay effects. Detect repeated prompts and reject mismatched description counts.

## [1.1.158] - 2026-11-03

### Changed

- Simplify the campaign home to one list with confirmed deliveries, pending
  work and direct next actions. Separate ongoing, attention and finished
  campaigns; retain product filters, account plans and the creation wizard.
  Approved videos are no longer counted as delivered, and unavailable portal
  status is shown explicitly. File-only campaigns label ready files separately.
- Default campaign lyric review to calendar order while retaining effort and
  learning modes and preserving the order of recently saved drafts.

## [1.1.157] - 2026-11-03

### Changed
- Release editor and campaign-confirmation row locks before returning conflicts, refusals or no-op responses, preventing concurrent requests from blocking the API.
- Open account delivery reviews in the environment that owns the original job; do not offer broken links for deleted originals.
- Promote the audited staging release to production, including campaign batch designs, lyric looks, delivery planning and operator activity.
- Join production and staging migration histories with a no-op merge revision; retain existing production delivery product snapshots.
- Preserve the updated audio dependencies and empty security exception list.

## [1.1.156] - 2026-11-03

### Fixed

- Allow explicitly granted campaign reviewers to confirm reviewed lyrics and
  quality windows across team boundaries, matching their existing editor
  access. The confirmation buttons no longer return a hidden 404 for shared
  campaigns. Revision/content binding, audit attribution and revoked-grant
  isolation remain enforced; confirmation does not approve or change lyrics.

## [1.1.155] - 2026-11-03

### Added

- A three-step campaign batch designer: choose the photo/video split and photo
  effects, select compatible lyric looks, then review exact counts and generate.
  Mix songs with a stable seed while preserving exact background quotas and
  balanced look/effect counts; preview account impact separately from the lot.
  Frozen confirmation preserves pinned designs and excludes unready songs from
  generation, with current-revision checks before submitting the confirmed set.
- Personal campaign production on Home and Campaigns, with Today/Yesterday,
  an Argentina-time date selector, campaign breakdown and song list. Attribute
  first successful renders to the initiating operator, not the account owner;
  show re-edit requests separately and enforce current campaign access.

### Changed

- Typography and lyric edit descriptions explain asset reuse and the required
  new render instead of promising no additional cost.

## [1.1.154] - 2026-11-03

### Fixed

- Detect the language independently for each vocal section during automatic
  WhisperX transcription. A quiet or instrumental intro no longer assigns one
  uncertain language to the entire song. Retry uncertain sections with an
  independent recognizer under a shared deadline, retain recognition evidence,
  and preserve absolute timestamps and mixed-language lyrics.
- Decline Spanish-only CTC alignment for mixed-language text, and keep re-sync
  polling attached to the original task until completion or its bounded timeout.
  Failed re-sync attempts preserve the operator's pasted lyrics.

## [1.1.152] - 2026-11-02

### Security

- Upgrade CPU PyTorch to 2.13.0 and TorchAudio to 2.11.1, removing all eight
  expired security exceptions. Preserve the CTC aligner and use bounded
  SoundFile decoding in place of the removed TorchAudio I/O APIs.

### Added

- Delivery plans by campaign and client portal account, with delivered,
  generated, in-progress and pending Veo/photo-effect totals, monthly filters
  and a reviewed 50/50 allocation that preserves pinned choices. Background
  assignment and generation are separate actions; stale plans require a new
  preview. Art Tracks remain outside the lyric-video mix.

## [1.1.151] - 2026-10-30

### Added

- La campaña CancioneroRock de septiembre muestra una pestaña de 17 canciones prioritarias de la auditoría de Ricardo, con líneas concretas, motivo de revisión, estado actual y acceso directo al editor. Distingue las correcciones guardadas de los casos que requieren escucha manual antes de generar.

## [1.1.150] - 2026-10-28

### Added

- El portal Argentina separa Art Tracks Artistas, HitsDeSiempre Lyrics/Art Tracks y CancioneroRock Lyrics/Art Tracks. Conserva Todos y Otros videos para las entregas históricas sin clasificación.
- La categoría de producto queda guardada al publicar cada entrega y viaja en el listado del portal; no depende del nombre de la canción ni de una consulta al Job de staging.

## [1.1.149] - 2026-10-27

### Added

- Acceso de revisión por campaña para usuarios de otro espacio de trabajo: la campaña aparece en su lista y permite abrir audio, forma de onda y editor de letras sin conceder acceso al resto de los jobs del propietario. El permiso queda en una tabla revocable y se registra al asignarlo.

## [1.1.148] - 2026-10-27

### Fixed

- La reparación de letras de campaña también reevalúa borradores sin encabezado editorial cuando la transcripción acústica final corrigió el rechazo inicial. Mantiene las mismas verificaciones de audio, letra y revisión del editor antes de sincronizar.
- El arranque de la API en pruebas ya no deja hilos de mantenimiento vivos entre instancias de TestClient, evitando interferencias en verificaciones de auditoría y conexiones PostgreSQL.

## [1.1.147] - 2026-10-27

### Fixed

- Las letras oficiales de campañas omiten el encabezado editorial `Letra de <título>` al comparar y sincronizar con el audio. Se conserva el texto original y su huella; la letra cantada tiene una huella propia en la auditoría.
- Herramienta de reparación para borradores de campaña sin cambios humanos: vuelve a comprobar la letra contra el audio exacto y sincroniza solo las canciones que superan el control acústico. Conserva revisión del editor y auditoría; deja intactas las discrepancias.

## [1.1.146] - 2026-10-27

### Fixed

- Los videos de revisión de campañas esperan que la persona pulse Play. Al aprobar y avanzar al siguiente, el nuevo video tampoco reproduce audio automáticamente.

## [1.1.145] - 2026-10-27

### Added

- Campañas separadas por producto y canal: Art Tracks Artistas, HitsDeSiempre Lyrics y Art Tracks, y CancioneroRock Lyrics y Art Tracks. La selección acompaña la creación y puede corregirse desde la configuración.
- Cargador de Art Tracks por terminal con subidas paralelas y reanudables para lotes grandes.

### Fixed

- El importador de Art Tracks reconoce archivos `Título_Artista_ISRC` y asocia la portada del mismo nombre. Un año dentro del título ya no se confunde con el código técnico; repetir el manifiesto repara portadas pendientes sin duplicar canciones.
- El cambio de producto de una campaña no invalida una previsualización creativa en curso.

## [1.1.144] - 2026-10-24

### Fixed

- La división de frases detecta cualquier capa vocal anterior que siga activa, aunque termine la tarjeta inmediatamente anterior. Ante superposiciones anidadas conserva todas las tarjetas para revisión; una voz ya terminada no bloquea cortes posteriores. Incluye regresiones del caso y de la preservación atómica.

## [1.1.143] - 2026-10-23

### Added

- División final de frases para transcripciones nuevas, con propuesta en shadow por defecto, aplicación condicionada a evidencia validada y autorización propia, preservación de texto y bordes, IDs únicos y pendientes de escucha. Worker y rutas HTTP comparten el mismo contrato.
- Evidencia privada recuperable y aviso de cortes aplicados/propuestos en el editor, conservados frente a reevaluaciones y marcados como anteriores después de editar. Incluye previsualización local sin escrituras en canciones.

### Fixed

- Conserva el arreglo de audio del editor y las alertas de frases largas/repetidas por aparición, sin sustituir los cambios recientes de campañas y finanzas de staging.
- El formateador ortográfico ya no acepta dividir tarjetas ni inventar tiempos proporcionales. Las divisiones usan únicamente relojes actuales, completos y contenidos, y se rechazan si cambian el audio, la revisión o el documento durante el cálculo.
- La calidad y los hashes finales se vinculan a la precisión temporal que persiste el editor. No se vuelve a retimar durante la medición posterior a una división.


## [1.1.140] - 2026-10-22

### Changed

- Campañas: la lista deja de ser una grilla plana ordenada por fecha de creación. Arriba, **Para hacer**: sólo las campañas con letras, videos o cambios del cliente esperando, primero los pedidos del cliente más antiguos. Abajo, **todas las campañas agrupadas por lote** (el primer tramo del nombre: "UMG Chile", "UMG Agosto 2026"), en filas compactas que muestran el nombre sin el prefijo del lote, así lo que distingue a cada campaña ya no queda cortado. Los lotes con trabajo vivo arrancan abiertos y con lo activo primero; los terminados, cerrados. Un prefijo usado una sola vez va a "Otras campañas" y las canceladas quedan juntas y cerradas al final, sin botones de "Revisar". Buscar abre todos los lotes.

## [1.1.139] - 2026-10-21

### Changed

- Simplify campaign video generation to photo or video, then Bokeh, Chispas or a half-and-half photo split. Keep typography, custom distributions, contracts and technical controls inside collapsed advanced options.
- Show the actual assignment before generating, then save the design and start the approved songs from one final action. Keep Veo Lite for video backgrounds and preserve approved lyrics and timings.

### Fixed

- Remove the unexplained required change-note blocker by recording an automatic audit reason when the optional note is empty.
- Prevent duplicate submission when entering generation from the design summary; preserve queue-capacity handling and review of pinned exceptions.

## [1.1.138] - 2026-10-21

### Added

- Finanzas → **Mix de fondos**: cuántos video lyrics publicados en los portales de UMG llevan fondo de video Veo y cuántos foto + efecto (el contrato pide 50/50). Se tildan las campañas que entran en la cuenta y calcula el porcentaje, cuántas fotos faltan para empatar, cuántas de cada tipo faltan para una meta de videos, y marca los Veo que no son Lite. El tipo de fondo sale de lo que generó el pipeline, no del estilo elegido en el wizard. Sólo lectura.

## [1.1.137] - 2026-10-21

### Security

- Pillow 12.3.0 → 13.0.0: corrige ocho vulnerabilidades al abrir archivos TIFF, GIF, PDF, PPM y EPS maliciosos (CVE-2026-112395, -112397, -112400, -112404, -112895, -112896, -112897 y -112899). Las fuentes, la onda de los art tracks y los efectos dan idénticos; los redimensionados cambian por redondeo, sin diferencia visible (PSNR de 55 a 66 dB en portadas y thumbnails).

## [1.1.136] - 2026-10-19

### Fixed

- Los Art Tracks creados individualmente se publican en el portal UMG como referencias al render vigente, con ProRes bajo demanda y la etiqueta "Art Track". No se copian archivos al publicar.

## [1.1.135] - 2026-10-16

### Fixed

- Finanzas: una cuota cerrada con los números acordados, pero todavía no pagada, sigue mostrando el botón "Registrar pago al socio" y el pago conserva la liquidación acordada. Antes el botón desaparecía al cerrarla.

## [1.1.134] - 2026-10-16

### Changed

- **Finanzas se completa solo y cada liquidación es confiable.**
  - La producción (IA y operadores) se asigna sola a la cuota de las piezas que produjo, por orden de entregas (FIFO), sin marcarla a mano.
  - Servidores y herramientas van a su mes. Con contratos superpuestos, cada entrega cuenta para un solo contrato y los costos se reparten según el peso de cada cuota.
  - Operadores externos automáticos: letras aprobadas × tarifa + comisión, por persona.
  - Producción interna automática: días hábiles × horas × tarifa, desde una fecha. Sin esa fecha no se calcula.
  - OpenAI entra en los costos automáticos con `FINANCE_OPENAI_AUTO=1`.
  - Botones **Registrar cobro** (pesos y tipo de cambio, admite cobro parcial) y **Registrar pago al socio**.
  - Al pagar al socio, la liquidación queda **congelada** con los números pagados. Lo que llega después va a la próxima cuota abierta, y si se edita un renglón ya pagado, se avisa la diferencia.

### Fixed

- Lo hallado en dos auditorías:
  - **Cobros y pagos al socio exigen cuota.** No pueden caer en la cuota de su mes de carga. Los renglones viejos que no la tienen toman la de su propio mes.
  - **Recurrentes:** ya no arrastran la cuota ni datos de cobro, y un cambio de precio reemplaza al anterior.
  - **Lo cargado a mano pisa a lo automático** según la fuente: "R2" equivale a "Cloudflare R2", y Google Workspace ya no tapa a Google Cloud.
  - **Ingreso:** en una cuota cobrada es lo que entró, no la cuota completa.
  - **Cuotas sin cobrar:** no muestran ganancia ni socio, y lo copiado sale marcado como PROYECCIÓN.
  - **Rango Desde/Hasta:** la liquidación ya no depende de él.
  - **Importar y exportar:** el CSV exporta el payload, el contrato y los parámetros. La importación no duplica renglones idénticos y nunca borra el contrato ni los parámetros. El reemplazo se hace por mes, sección, proveedor y contrato.
  - **Números en formato es-AR:** "1.535" se lee como 1535 y se pueden tipear decimales.
  - **Borrar:** vaciar una celda borra el renglón con confirmación (un monto vacío dejaba el costo en 0). Borrar desde Movimientos también pide confirmación.
  - **Fecha del pago:** se toma la local.
  - **Métricas:** respetan el rango visible.

## [1.1.133] - 2026-10-15

### Changed

- La barra lateral del admin vuelve a la identidad de Genly: fondo oscuro, logo, etiqueta "Admin" y acentos violeta. El contenido sigue en claro para leer números.
- Finanzas → **Liquidación por cuota** pasa a ser un dashboard:
  - Cuatro números grandes: cobrado (con ARS y BNA), costos, ganancia con margen y la parte del socio con su estado de pago.
  - Una barra "a dónde va cada dólar" que reparte la cuota entre costos, socio y Genly, con etiquetas.
  - Costos por categoría como barras desplegables, con el detalle por proveedor y su comprobante.
  - Las 6 cuotas del contrato, cada una con su estado: cobrada, sin cobrar, futura o pagada.
  - El acuerdo con el socio, plegable.

## [1.1.132] - 2026-10-15

### Changed

- **El admin pasa a ser un entorno aparte**, a pantalla completa y con barra lateral propia. Ya no lleva la barra lateral ni la barra superior de la app, y tiene un botón "Volver a Genly".
  - El tema es claro, con más contraste y letra más grande para leer cifras y tablas.
  - Todas las secciones existentes se adaptan solas, sin cambios de lógica.
- **Finanzas usa un solo criterio para el reparto con el socio: la liquidación por cuota.**
  - "Contrato y reparto" suma solo las cuotas cobradas. Las cuotas sin cobrar se muestran como proyección.
  - Se quitaron los escenarios por tarifa por hora.
  - "Resultado por mes" queda como vista contable por mes calendario.
  - Las métricas de horas salen de los renglones de operadores.

### Fixed

- Las sparklines de las tarjetas ya no se pintan negras cuando la etiqueta tiene espacios o acentos.
- El panel de ayuda cerrado ya no proyecta una franja de sombra en el borde derecho.

## [1.1.131] - 2026-10-15

### Added

- Finanzas → **Liquidación por cuota**: la tabla que se le manda al socio cada mes. Muestra lo cobrado y su tipo de cambio, IA, servidores, herramientas y operadores (personas y horas), total de costos, ganancia y la parte del socio en dólares y en pesos.
  - Muestra cuánto le corresponde al socio, cuánto se le pagó y cuánto queda pendiente, junto con el acuerdo vigente.
  - Incluye un botón para copiar la liquidación como texto y mandarla.
  - Los costos de producción se imputan a la cuota de las piezas que produjeron (nueva columna "Cuota" en Movimientos). Servidores y herramientas van al mes en que se usaron, y cada costo se cuenta una sola vez.

## [1.1.130] - 2026-10-15

### Fixed

- El costo de Replicate se calcula con la tarifa del hardware de cada modelo: WhisperX corre en A100. Antes se usaba una única tarifa de T4 y WhisperX quedaba unas 6 veces por debajo.

### Added

- Nueva sección **Finanzas** en el admin, sólo para super-admin. **Resultado por mes** es una planilla por devengado: ingreso de lo entregado por el precio del contrato, costos directos, mano de obra pagada, margen bruto, estructura, resultado operativo, trabajo del equipo y reparto. Las celdas se cargan con un clic y cada número indica su base: factura, API, captura, estimado o imputado. **Contrato y reparto** muestra el cupo, lo recibido, lo entregado, lo cobrado y el anticipo de cada contrato, la cuenta del socio con parámetros editables y escenarios por tarifa por hora. **Métricas** muestra indicadores de negocio y de operación: piezas, material recibido, tiempo de entrega, pedidos de cambio y letras aprobadas por persona. **Movimientos** permite editar renglón por renglón e importar o exportar CSV. **Criterio** explica cómo se calcula y qué mira cada rol.
- Los montos no viven en el repositorio: se cargan desde la UI o importando un CSV y se guardan en la nueva tabla `finance_entries` (migración aditiva). El audit registra cada cambio, sin montos.
- La planilla se completa sola cada mes:
  - Railway, Google Cloud, R2 y Replicate salen del recolector diario de costos, y se marca si el mes está incompleto.
  - Los gastos marcados como mensuales se repiten.
  - El pago a operadores se calcula como letras aprobadas × tarifa por canción, más la comisión.
  - Lo cargado a mano siempre reemplaza al valor automático.
  - Un recuadro de cierre del mes muestra qué falta.
  - El reparto con el socio se puede ver en pesos y junto al historial de pagos.

## [1.1.129] - 2026-10-14

### Fixed

- Guardar una edición de Art Track libera la transacción de base de datos antes de consultar storage, subir la portada o cancelar prewarms. La comprobación del audio tiene un límite de dos segundos y distingue una caída del servicio de un archivo ausente. Título, artista, portada, parámetros y orden de render se guardan juntos; una edición concurrente se rechaza y el portal se marca para actualizar sólo después del guardado.
- Ante una desconexión, el formulario conserva los cambios y explica cuándo hay que revisar el estado antes de reintentar. No reenvía automáticamente una operación cuyo resultado no se pudo confirmar y evita renders duplicados por doble clic.

## [1.1.128] - 2026-10-14

### Fixed

- **Resolver con revisión humana** permite cerrar un pedido cuyo video corregido ya está en el portal, aunque el editor, ProRes o el control textual no puedan acreditar el cambio. Muestra la versión publicada, exige revisar cada punto, un motivo visible al cliente y confirmación explícita. La decisión queda vinculada al pedido y a esa publicación; si cambian, hay que revisar otra vez. Cierra sólo el pedido elegido y conserva la aprobación independiente del cliente, los archivos y los demás pedidos.

## [1.1.127] - 2026-10-14

### Fixed

- Los administradores pueden corregir art tracks de otra cuenta, igual que al revisarlos y aprobarlos. La edición ya no falla con «Job not found»; la portada y el render conservan la cuenta y el plan del dueño original. El acceso queda auditado y los usuarios regulares siguen limitados a su propia cuenta.

## [1.1.126] - 2026-10-13

### Fixed

- Los pedidos de cambio cuyo comentario tiene errores de escritura pueden cerrarse con **Resolver con revisión manual** después de revisar el video publicado. El operador tiene la decisión final: debe marcar todos los puntos, explicar las diferencias y confirmar que el pedido está atendido. El motivo queda visible al cliente y la auditoría registra las frases rechazadas y la versión revisada. Si cambia el pedido, la letra o el corte, se exige una nueva revisión. El cierre no edita la letra ni vuelve a publicar el video.
- La frase de Tango «Y tu figura de LARGURA interminable» ya no se ignora por confundir «interminable» con una instrucción de timing.
- El detalle de un pedido adapta sus columnas al ancho disponible para que el checklist y el motivo de cierre se lean en tarjetas angostas.

## [1.1.124] - 2026-10-09

### Security

- El JWT pasa de `python-jose` (sin mantenimiento; CVE-2026-85394 sin versión corregida) a PyJWT 2.15. Los tokens emitidos antes siguen valiendo, así que nadie pierde la sesión. Se siguen exigiendo HS256 y el vencimiento, y un `iat` apenas en el futuro (diferencia de reloj entre réplicas) se acepta como antes. Se retiran las excepciones de `python-jose` y `ecdsa`.

## [1.1.123] - 2026-10-08

### Added

- Tabla interna `review_signal_records` (revisión Alembic `c1d3e5f7a9b2`) que guarda, tal como se calcularon, los puntos de la revisión rápida (una fila por punto, job y revisión del editor) y las propuestas de `repetition_reconcile`, tanto las aplicadas como las declinadas con el motivo del gate. Con el gate de mutación cerrado, el post-pass corre en sombra sólo para registrar lo que habría hecho, como declinado con motivo `mutation_not_authorized`, sin cambiar el resultado del job. Sirve para medir después cuántos errores de texto reportados por el cliente ya estaban marcados por cada señal. Detrás de `REVIEW_SIGNALS_PERSIST_ENABLED`, apagada por defecto. La escritura se hace en segundo plano, sin duplicados y sin frenar al editor ni al pipeline: si falla, se registra en el log y el proceso sigue. Nada del producto lee esta tabla.

## [1.1.122] - 2026-10-08

### Added

- Evento de medición `editor_audio_played`: qué tramos del audio sonaron de verdad en el editor. Acumula los intervalos reproducidos (un salto abre un tramo nuevo, la pausa no cuenta, los tramos que se tocan se fusionan) y los envía como pares `[inicio_ms, fin_ms]` (hasta 64 por evento) junto con el tiempo reproducido, la velocidad y la duración del audio: cada 30 s mientras suena, 5 s después de una pausa o del final, al aprobar y al ocultar o cerrar la pestaña. Solo números: nunca texto de la letra. El backend valida los pares con un validador dedicado (enteros, inicio < fin, dentro de 0..86.400.000).
- `scripts/report_listening_coverage.py` (solo lectura): por operador y por canción, % de líneas de la primera versión aprobada que se escucharon antes de aprobar y % de la canción reproducida.

### Fixed

- Los eventos del editor guardan la hora en que ocurrieron (`occurred_at`). El cliente nunca la mandaba y quedaba vacía; si falta o es implausible (posterior a la llegada o de más de 24 h antes) se usa la hora de llegada.
- Los eventos del editor de un admin de plataforma sobre canciones de otro tenant ya no se descartan. El editor le permite trabajar sobre esas canciones, pero `/analytics/events` buscaba el job sólo dentro del tenant del usuario y rechazaba en silencio todos sus seeks, aperturas, guardados y aprobaciones. No cambia el editor ni lo que ve el operador.

## [1.1.121] - 2026-10-08

### Added

- `CHANGE_REQUEST_PUBLISH_GUARD_ENABLED` (apagada por defecto): publicar o re-enviar una canción cuya letra aprobada es anterior a un pedido de cambio que sigue abierto (incluidas variantes y regenerados de la misma canción) se rechaza con `change_request_newer_than_version` y la lista de pedidos. Vale para el envío por campaña (canción por canción: las demás siguen), para "Enviar a UMG" y para la publicación desde Cambios. "Publicar igual" exige un motivo y queda auditado. Un pedido sólo visual se compara contra el último render, no contra la letra. El diálogo de envío muestra las canciones frenadas con sus pedidos y ofrece "Publicar igual" con motivo obligatorio.
- Con la misma variable, un pedido de texto ya no se cierra "por publicación" si el texto pedido no aparece en la letra publicada (cerca del tiempo citado o en cualquier parte de la canción, sin distinguir mayúsculas, tildes ni puntuación): queda abierto, se registra qué frases faltan y la publicación sigue igual. Los pedidos de timing, visuales o de prosa sin texto extraíble se cierran como hasta ahora.

## [1.1.120] - 2026-10-08

### Added

- `WHISPERX_RECONCILE_KEEP_WORDS` (apagada por defecto): cada línea de WhisperX reconciliada con la letra de referencia conserva las palabras de la ventana donde se ancló, con su score. Antes se volvían a pegar por posición, se corrían en cuanto el alineado saltaba una palabra y, sin score, el pipeline las borraba: el 95 % de esas líneas llegaba al editor sin palabras. Una línea cuyas palabras no describen su texto queda sin palabras, como hoy. No cambia el texto ni el inicio ni el fin de ninguna línea. La clave entra en la huella de configuración del pipeline.

## [1.1.119] - 2026-10-07

### Fixed

- Las copias históricas de videos pueden recuperar la referencia de letra desde la evidencia inmutable de audio completo de su original, si coinciden cuenta, archivo y revisión del audio. Se admiten las hipótesis de audio completo capturadas sin referencia previa. La recuperación mantiene la aprobación humana de cada versión y rechaza evidencia dañada, snapshots faltantes obligatorios y audio diferente.

## [1.1.118] - 2026-10-07

### Added

- Evento de medición `editor_line_structure_changed` cada vez que el operador parte o une una línea. Registra cómo se resolvió el timing (palabras reales, palabras que ya no coinciden con el texto, uno solo de los dos lados con palabras o línea sin palabras), qué lo disparó (Enter, botón, división masiva, diálogo de wrap, referencia o Backspace en línea vacía) y la duración de la línea. Solo contadores y enums: nunca texto de la letra. No cambia cómo se parte ni cómo se une.

## [1.1.117] - 2026-10-06

### Fixed

- Los efectos reactivos, incluido pulso de graves, renderizan canciones con cientos de beats sin exceder la profundidad del parser de FFmpeg. La máscara conserva todos los pulsos y su intensidad, y se calcula sobre una imagen pequeña antes de ampliarla al tamaño del video.

### Added

- Preset reutilizable UMG de foto fija inspirada en la letra, Poppins Bold en mayúsculas y reparto equilibrado entre bokeh, luces, polvo de luz, chispas, confeti, película y pulso de graves. El ayudante por API guarda estilos, verifica las aprobaciones existentes y envía una selección fija por tandas, con progreso persistente y reanudación sin duplicados.

## [1.1.116] - 2026-10-06

### Fixed

- El editor conserva la revisión asociada a la letra en pantalla cuando una consulta de diagnóstico encuentra cambios de otra sesión. El siguiente guardado combina las versiones antes de escribir, evitando que una copia anterior sobrescriba una corrección completa. Las acciones que reemplazan la letra adoptan el texto y su revisión juntos.

## [1.1.115] - 2026-10-05

### Added

- `CTC_ALIGN_UNKNOWN_LANG_JOB_ES` (apagada por defecto): el alineado CTC acepta una letra cuyo idioma el detector de texto no puede decidir ("unknown", típico de textos cortos o repetitivos) si el job está en español. El piso de mediana de score sigue declinando un idioma equivocado; un texto detectado como inglés sigue fuera.

## [1.1.114] - 2026-10-05

### Changed

- `/health` muestra, para cada variable de timing, el valor efectivo, su origen (`env`, `default`, `empty` o `invalid`) y el valor crudo, en `timing_config_parity.effective_*`. Antes, "sin setear" y "0" se veían iguales: `LYRIC_LEAD_IN_MS` aparecía en 0 aunque se aplicaban 80 ms. La vista es informativa y no cambia el gate de paridad.

## [1.1.113] - 2026-10-05

### Fixed

- Permitir aprobar y re-renderizar correcciones de videos ya generados en campañas completadas. Las campañas pausadas o canceladas siguen bloqueadas, y se conservan la aprobación de letra/audio/revisión y los límites de generación y revisión final. No se reabre la campaña ni se inicia una nueva tanda de transcripciones.

## [1.1.112] - 2026-10-05

### Added

- Aire mínimo antes de la línea siguiente (`LYRIC_MIN_GAP_MS`, apagado por defecto). Con un valor mayor a 0, el fin de una línea se recorta para dejar ese aire, sin cortar más de 0,10 s de la última palabra ni dejar la línea en menos de 0,3 s, y sin tocar líneas bloqueadas. Con 0 el comportamiento es el de siempre.
- Prueba prospectiva A/B del aire mínimo en campañas UMG nuevas de staging (`LYRIC_MIN_GAP_AB_ENABLED`). La asignación alterna por job y queda en el registro de auditoría: brazo A sin cambios, brazo B con 300 ms. Los jobs ya aprobados nunca participan.

## [1.1.111] - 2026-10-05

### Added

- Con `EVIDENCE_PERSIST_V2` (apagada por defecto), cada línea de máquina guarda señales que antes se calculaban y se descartaban:
  - parecido entre el texto y lo que oyó el ASR;
  - canto sin cartel antes y después de la línea;
  - milisegundos por carácter (línea truncada);
  - mediana y mínimo del score por palabra;
  - un marcador positivo de la validación de timing por palabra.

  El acuerdo del consenso dirigido por línea queda en el registro de auditoría. Es solo escritura: no cambia texto, timing ni decisiones.

## [1.1.109] - 2026-10-03

### Fixed

- Los renders y correcciones de campañas con una especificación UMG conservan su resolución y fps exigidos aunque el perfil heredado del trabajo diga `youtube`. Evita que un video de 29,97 fps vuelva a salir a 24 fps al corregirlo.

## [1.1.108] - 2026-10-03

### Fixed

- El portal exige la revisión y la fecha del corte que el cliente vio antes de aceptar una aprobación. Rechaza páginas desactualizadas y entregas ocultas o en actualización; la aprobación vuelve a estar disponible tras revisar la versión publicada.

## [1.1.107] - 2026-10-03

### Fixed

- El alineado CTC ya no estira una palabra a través de un silencio cuando una
  sola de sus letras queda del otro lado de la pausa. Sobre el stem vocal, si
  entre dos letras de la misma palabra hay al menos 0,8 s seguidos sin voz, la
  palabra se queda con el tramo cantado y su borde se ajusta a la voz medida
  (Carajo "Hacerse Cargo": el primer "Bien" del puente pasa de 109,16–112,88 a
  111,85–112,88 y el "bien" del final de 178,12–184,76 a 178,12–180,05, en vez
  de engancharse a un "¡No!" gritado fuera de la letra). Texto, orden y
  cantidad de palabras no cambian. No aplica al alinear sobre la mezcla.
  Ajustable con `CTC_UNVOICED_SPLIT_GAP_S` y desactivable con
  `CTC_UNVOICED_SPLIT_ENABLED=0`.
- El recorte de bordes de baja confianza ahora ajusta la palabra a la región
  de voz que más se superpone con ella, no a la primera que toca (que solía
  ser la cola de la línea anterior y dejaba el recorte sin efecto).

## [1.1.106] - 2026-10-03

### Fixed

- Cambios UMG: cerrar un pedido cuyo video corregido ya está publicado exige
  revisarlo punto por punto. El panel separa el pedido en sus puntos, muestra
  qué dice el video en cada tiempo citado y "Dar por resuelto" se habilita
  sólo cuando están todos marcados. Que exista un corte corregido no prueba
  que tenga todas las correcciones (5 de 10 pedidos del 3-oct estaban
  incompletos).

## [1.1.105] - 2026-10-03

### Fixed

- El alineado forzado local (cuarta etapa de re-sincronizar letra) ya no
  declina siempre con `TypeError` cuando el detector léxico no reconoce el
  idioma de la letra: stable-ts exige un idioma y recibía `None`. Ahora el
  idioma se detecta una vez sobre el audio mezclado (nunca sobre el stem),
  restringido a los seis idiomas soportados (job daa625bed6f1, IKV
  "DJ Droga"). El log de declinación incluye el mensaje del error.

## [1.1.104] - 2026-10-03

### Fixed

- "Dividir" en el editor de letra ya no borra el timing por palabra: cada mitad
  conserva sus palabras y el corte cae en la pausa real del canto (por ejemplo
  "Aprendamos a perdonar" / "y seremos perdonados"), en vez de partir por ancho
  de pantalla y repartir el tiempo por cantidad de letras. Aplica también a
  "Dividir todas" y al aviso de 3 líneas.

## 1.1.103 — 2026-10-03

- Todos los lyrics y art tracks ofrecen ProRes a pedido en ambos portales, incluso sin master guardado o Job local.
- La exportación conserva resolución/FPS del MP4 publicado y descarga automáticamente al terminar.
- Los masters usan la identidad de la fuente; una corrección no puede reutilizar el caché del corte anterior. El modo de último render sigue activo.
- Publicar un video no genera ProRes de forma masiva; se conservan aprobación, aislamiento por país y auditoría de descargas.

All notable changes to VideoLyricsIA (GenLy AI) are documented here. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [1.1.102] - 2026-10-03

### Changed

- Build downloadable ZIP bundles on disk and stream them in bounded chunks;
  release staged sources after archiving and clean up after interrupted sends.
- Query only the latest campaign verdict for each requested job and the latest
  heartbeat in the current editor session instead of loading full histories.
- Document a staging-only acoustic-feature cache retention canary and its
  performance, memory and rollback checks.

## [1.1.101] - 2026-10-03

### Fixed

- Cambios UMG: un pedido cuyo video corregido ya se publicó (por ejemplo desde
  el envío de una campaña sin tildar el pedido) se cierra con un clic,
  "Confirmar y dar por resuelto", y queda registrado como resuelto por la
  versión publicada. Antes sólo se podía cerrar "sin publicar" con una nota.
- Cambios UMG: en canciones de campaña, "Generar el video corregido" fallaba
  con `lyrics_and_timing_approval_missing`; ahora lleva al editor a aprobar
  letra y timing, que es lo que genera el video.
- Campañas: la bandeja muestra "Publicado: falta cerrar el pedido" en vez de
  "Sin atender", y el envío al portal tiene "Marcar todos" para los pedidos que
  resuelve.

## [1.1.100] - 2026-10-03

### Fixed

- Un fallo temporal del proveedor de ASR opcional ya no deja fuera de servicio
  todo el worker de calidad durante el arranque.

## [1.1.99] - 2026-10-02

### Fixed

- El portal informa cuando falla la preparación ProRes, permite reintentar sin
  reutilizar un job fallido de RQ y solo confirma que está listo cuando el
  master se verificó en R2.

## [1.1.98] - 2026-10-02

### Added

- Aprobación masiva de videos en QC desde la selección de la campaña, con una
  confirmación única, progreso y reintento de los que fallen. Tras aprobar,
  la selección pasa a la etapa de envío para publicarlos juntos al portal.
- La publicación de Art Tracks crea el registro de acceso en el portal sin
  copiar el MP4 en R2; el ProRes queda disponible para generación bajo demanda.

## [1.1.97] - 2026-10-02

### Fixed

- El botón para generar ProRes en el portal UMG aparece también en videos de
  campañas que no son Art Tracks cuando el MP4 publicado está disponible.

## [1.1.96] - 2026-10-02

### Added

- Versioned static source for the shared Argentina and Chile UMG portals,
  with separate Art Tracks and Other Videos sections. Versions are filtered
  independently so a song with both formats appears in both sections.
- Art Track ProRes preparation button compatible with the staging campaign
  API; the Vercel rewrite targets the live Railway staging API domain.
- Portal build option to preserve the live access hash and help content while
  updating the page, avoiding a password rotation during deployment.

### Fixed

- Download and ProRes preparation endpoints now reject hidden deliveries and
  files outside the published set, including requests made with a direct URL.
- ProRes progress polling now completes shared portal deliveries whose source
  Job belongs to the other environment.

## [1.1.95] - 2026-10-02

### Fixed

- Las entregas UMG antiguas con video publicado y sin entrada `umg_master` ahora muestran la opción para generar el ProRes desde el portal. La solicitud agrega el master a la versión publicada cuando termina.
- Las campañas difieren la transcodificación ProRes hasta que el cliente la solicita y permiten definir resolución, fps y perfil del master al crear el trabajo.

## [1.1.94] - 2026-10-02

### Added

- Optional mail to UMG when a correction they asked for is published (`umg_publication_notice.py`,
  `emails.send_umg_publication_notice`). OFF by default and with no recipients: nothing is sent until the owner sets
  `UMG_PUBLISH_NOTIFY_ENABLED=1` and `UMG_PUBLISH_NOTIFY_RECIPIENTS_ARGENTINA` / `_CHILE` (or
  `UMG_PUBLISH_NOTIFY_RECIPIENTS`; at most 10 valid addresses). Only a publication that closed client requests and
  whose files are visible to the client notifies (a plain re-send or a hidden delivery stays silent). The mail names the
  version and the portal, quotes what they asked for (escaped, capped) and links to the portal. Outside production the
  existing staging gate still applies: an address only receives from staging if it is in `EMAIL_STAGING_ALLOWLIST`.

### Fixed

- Reintentar automáticamente las solicitudes de publicación UMG y consulta del estado ProRes cuando la conexión con la API se interrumpe transitoriamente. Si no se puede confirmar el envío, el aviso pide verificar el portal antes de reintentar.

## [1.1.93] - 2026-10-01

### Added

- `scripts/railway_share_pipeline_config.py`: moves the pipeline/calibration/timing variables of a Railway
  environment into SHARED variables referenced by every service (`${{shared.KEY}}`), so the fleet runtime token
  cannot drift again. Dry run by default; only shares a key when every service holds the same value; writes
  with skipDeploys and verifies that the rendered value of every key is unchanged (nothing restarts, a later
  deploy resolves to the same values); idempotent; retries network blips. Applied on 2026-10-01 to staging
  (34 keys, 6 services) and production (30 keys, 4 services); `check_fleet_config_parity.py` stays OK in both.
  New keys that must stay uniform are added by running the tool again.

## [1.1.92] - 2026-10-01

### Added

- `scripts/check_fleet_config_parity.py`: compares the pipeline/calibration environment (the inputs of the fleet
  runtime token) across the services of a Railway environment and exits 1 listing the keys that differ. Production
  had drifted (quality-worker missing 15 variables, `CTC_ALIGN_MIN_MED_SCORE` set on some services only), which made
  quality jobs silently discard with `runtime_identity_mismatch` and `/health` report `fleet_runtime_token_mismatch`.
  The production services were aligned the same day; run the check before every promotion.

## [1.1.91] - 2026-10-01

### Added

- Production-capable switches for the two approval gates that did not exist in the
  production line, so a promotion can keep production's behaviour until the QC redesign
  is ready: `DELIVERY_QC_GATES_OFF` (delivery QC/preflight never blocks, any environment)
  and `LANGUAGE_REVIEW_ADVISORY` (the language review warns but never answers 409 on
  approve / approve-lyrics, any environment). Both are explicit operator env vars,
  default OFF (gates stay active), and are reported in `/health` under `features`
  (`delivery_qc_gates_off`, `language_review_advisory`). The older staging-only switches
  (`DELIVERY_QC_STAGING_GATES_OFF`, `LANGUAGE_REVIEW_STAGING_ADVISORY`) keep working and
  stay inert outside staging. Reports are still generated and shown; they only stop gating.

## [1.1.90] - 2026-10-01

### Fixed

Alignment of the production line (`tometh22/umg-chile-portal`) and `main` with staging:
the hotfixes that existed only there are now in staging, ported by hand (a plain
`git merge main` would duplicate tables and leave the app unable to start).

- Portal listing (`/api/deliveries/items`, from production `ace4063b`): the handler is no
  longer `async` (it did synchronous DB/Redis/R2 work on the event loop), all database
  state is read and the session released BEFORE any Redis/R2 I/O (PostgreSQL kills idle
  transactions after about a minute), the size cache uses one `mget` and a pipelined
  `setex`, and the HEAD fan-out has a hard 12 s deadline on the bounded metadata client.
  Keeps staging's client visibility rules, `files_hidden` and revision fields.
- Transcription retries (`main` #1218): a failure by deadline is deterministic, so the
  RQ retry of a job whose previous attempt hit the deadline is discarded instead of
  re-running (and re-billing) demucs + WhisperX; transient failures still retry. Failures
  now carry an `error_code`.
- ASGI replay (`main` #1220): the replay `receive` now propagates the real client
  disconnect instead of waiting forever, which could hang SSE endpoints.
- Provenance (`main` #1219): `ai_provenance.duration_ms` is split into queue time and
  inference time (`predict_time_ms`, `queue_time_ms`). New idempotent Alembic revision
  `ba888d1665d8`, re-chained behind `e5a7c9b1d3f6` (single head); the workers wait for
  its columns at startup.
- Gap-refetch gate (production `d8c45331`): `_reference_is_live` can no longer be unbound.

## [1.1.89] - 2026-10-01

### Security

- `transformers` 4.57.6 -> 5.18.0 (exact pin). The 4.x series ended at 4.57.6, which
  is affected by CVE-2026-80047, and every fix only exists in 5.x, so this is a
  major upgrade. The 6 temporary exceptions for `transformers` are removed from
  `security_exceptions.json` (the audit gate now passes with the 9 that remain,
  all `torch`/`ecdsa`). `safetensors` lower bound raised to 0.8.0 (what 5.x needs);
  `huggingface-hub` moves to 1.x transitively.
- Validation: on the real pinned CTC model (`jonatasgrosman/wav2vec2-large-xlsr-53-spanish`
  at its immutable revision) the emissions on a fixed 20 s signal are bit-for-bit
  identical to 4.57.6 (max abs diff 0.0, same vocabulary and blank id); the 227
  alignment/LoRA/anchor tests pass; the LoRA path (`PeftModel` + the ASR pipeline with
  word timestamps + `processor.save_pretrained`) loads and runs. No code change was
  needed.

## [1.1.88] - 2026-10-01

### Added

- Per-delivery control of what the CLIENT sees (Admin > Cambios UMG, "Qué ve el
  cliente"): **Automático** (default) hides the delivery while it has unpublished
  changes and shows it again when it is published, **Siempre visible** keeps the
  newest cut available, **Oculto** keeps it out of the portal until an operator
  changes it. The portal keeps the card (and the client's requests) and only drops
  the files (`files_hidden`). Only an edit IN FLIGHT (`editing`, `prores_pending`)
  auto-hides: a frozen snapshot is never hidden and a dead edit (`edit_failed`) is
  not either, so the operator is never left without a way out. A stale
  professional master is never served, even when forced visible. Previously
  issued signed links keep working until they expire (7 days). Publishing a
  manually hidden delivery now says so ("OJO: el cliente todavía no la ve"), and a
  hidden delivery cannot have a master prepared from the portal.
- Admin switch "Publicar sin copiar archivos": picks copy-the-files or no-copies
  publication without a Railway edit or deploy. Deployment-wide, so it asks for
  confirmation and only the super admin can change it. The panel choice overrides
  `PUBLISH_LATEST_POINTER`, which remains only the default.
- Campaigns: songs the client cannot see at all (hidden in EVERY portal they are
  published to) are reported as `portal_hidden` and worded accordingly ("Oculto
  para el cliente", "el cliente no ve el video hasta que lo publiques").

### Database

- `deliveries.client_visibility VARCHAR(10)`: nullable, no default, added with
  `IF NOT EXISTS` (Alembic `e5a7c9b1d3f6`). The portal rows live in the production
  database, so the column must exist there before staging reads it; code that
  ignores it keeps working. Also a local `system_settings` table (never the shared
  portal database).

### Changed

- No-copies publication wording no longer promises the client sees the new cut as
  soon as it renders: with the automatic mode they see it when it is published.

## [1.1.87] - 2026-10-01

### Fixed

- Publishing a correction is now ONE click even when the professional (ProRes)
  master is missing: "Publicar en el portal y dar por resuelto" starts the master,
  shows its progress, asks the server again by itself and publishes the same
  reviewed cut when it is ready (15 minutes maximum, then it hands control back
  with a clear message). The button stays disabled while it waits, and the old
  "Preparar el archivo profesional" step is now a small "Solo preparar" link and
  "Elegir formato y publicar" for legacy deliveries without a saved format.
- A second click can no longer start a second multi-GB transcode: operator-driven
  prewarm requests (enable-prores, publish, portal prepare, lazy download) return
  the live job instead of enqueueing again. The edit pipeline keeps its re-run.
- After a successful publication the screen no longer replaces "Publicada la
  versión N" with "preparation finished, this does not publish".

- Campaigns: deliveries published before fingerprints existed (legacy rows) were
  never flagged as outdated, so a corrected video looked up to date under
  "Entregada". They are now detected with the same evidence the admin screen uses
  (the job was overwritten after the portal last received it).

### Changed

- Songs with a cut newer than the portal's are split by what the operator must do
  next: "Listas para reenviar" (approved, only need sending) and "Corte nuevo sin
  aprobar" (approve first). The banner says how many of each and links to each
  list, the filter has both options, every song carries a matching mark
  ("Listo para reenviar" / "Falta aprobar el corte nuevo"), and the Entregada tab
  shows how many of its songs need resending. The pipeline flags expose
  `resend_ready` and `resend_review`.

## [1.1.86] - 2026-09-30

### Changed

- Admin > Cambios UMG shows a three-step correction flow (Corregir, Generar el
  video nuevo, Publicar) with ONE primary button per state named after what it
  does ("Corregir en el editor", "Generar el video corregido", "Publicar en el
  portal y dar por resuelto"). AI suggestions become an optional helper,
  closing without publishing is a small collapsed link that still requires a
  reason, and publication errors explain what happened and what to do instead
  of the generic "El servidor no aceptó la publicación". QC/preflight wording
  only appears when the gate is actually blocking.
- The client change inbox in campaigns shows the same three steps per request.
- Wording about what the client sees follows `publication_mode`: it no longer
  says "the portal keeps the previous cut" when the portal serves the newest
  render, and the campaign banner and chips are decided per song.
- Review fixes: Ctrl/Cmd+Enter on a focused secondary button no longer runs the
  primary action (publishing); the "render submitted" notice picks its wording
  after the publication mode is known; a confirmed portal send forgets its
  idempotency key and a deduplicated one says so; a retry the server refuses is
  explained in words and only offered once the send stopped or stalled; an open
  close-form is not inherited by another request.

## [1.1.85] - 2026-09-30

### Fixed

- Campaign portal sends: a song that raises no longer stops the songs after it
  (each song is isolated, processed in a stable order, and a failure marked
  earlier is no longer rolled back by a later crash); `stale_approval` is not
  offered a retry that can never succeed; an unreachable Redis is no longer read
  as "no job" (no re-queue on a guess); the stalled-send sweeper skips locked
  operations and moves on from ones it cannot re-queue; the list of requests a
  send may close is capped.
- A client request can only be closed by a publication if it was submitted
  before the editor save that holds the fix and before the render finished, and
  the job has an editor document; the inbox uses the same rule.
- The change-request notification subject can no longer be broken by a newline
  in the artist or song.
- An accepted `/edit` now marks the job's deliveries as changing immediately, so
  the old broadcast master and the client's approval do not look current while a
  re-render is in flight. The portal hides a stale ProRes master for any row
  marked stale (any reason), independent of the publication mode, because
  staging and production share the deliveries database.
- A job whose R2 files an active portal delivery without a snapshot still
  serves can no longer be deleted (single and bulk); a clear 409 explains why.
- `portal_serves_latest` is decided per delivery (a frozen snapshot keeps
  serving the old cut) instead of by the global publication flag.

## [1.1.84] - 2026-09-30

### Added

- `PUBLISH_LATEST_POINTER` (off by default): publish to a client portal without
  copying any file. The portal then serves the job's newest render, publishing
  becomes a few database writes instead of minutes and several GB of copies per
  portal, and nothing is frozen before a re-render. ProRes masters stay hidden
  while a re-render is in flight so the client never gets the old master next
  to a new MP4. Existing snapshots are untouched until their next publication.
- The campaign pipeline and `/admin/change-requests` report `publication_mode`;
  the campaign UI says "corte nuevo sin registrar" instead of "portal
  desactualizado" when the portal already serves the newest render.

## [1.1.83] - 2026-09-30

### Added

- Campaigns get a "Cambios del cliente" view with the client change requests of
  that campaign (portal, step, wait against a 48 business hour goal, the
  client's own approval), a banner with how many songs have a cut newer than
  the client portal, and "Cerrar con nota" for the campaign owner and admins.
- A campaign portal send can close the client requests the operator ticks
  (and only those), with a note the client reads. Every id is validated with
  one rule at send time and again by the worker; nothing is closed by default.
  New local column `delivery_batch_items.change_request_intent` (additive
  migration `d3f5a7c9e1b4`, also required by the worker schema gate).
- Everything is behind `CAMPAIGN_CHANGE_REQUESTS_ENABLED` and
  `CAMPAIGN_CHANGE_REQUEST_ACTIONS`, both off by default.

## [1.1.82] - 2026-09-30

### Added

- Staging-only kill switches so corrections can be published while delivery
  QC is being redesigned: `DELIVERY_QC_STAGING_GATES_OFF=1` stops the delivery
  QC/preflight gate from blocking approval and publication, and
  `LANGUAGE_REVIEW_STAGING_ADVISORY=1` stops the language review from returning
  `language_review_unresolved` on approve and approve-lyrics. Both are inert
  unless `ENVIRONMENT` is exactly `staging` and default to off; reports are still
  generated and shown.

## [1.1.81] - 2026-09-30

### Fixed

- Regenerating a background from the editor opened with "Editar letra" in
  Cambios no longer answers 409: the proposal fence only applies when the
  request carries a proposal, operation or preview hash. The edit idempotency
  key now includes the edit type and a per-submit nonce.
- A campaign send to a client portal fails per song instead of aborting: an
  ambiguous replacement or an unexpected error marks only that song, the
  operation ends as partial, can be retried (`POST /delivery-operations/{id}/retry`)
  and the reconciler re-queues one that lost its worker. The backend now
  enforces the campaign's fixed portal and audits each published song.
- The client change-request notification names the portal (Argentina/Chile),
  links straight to the request and can also reach the campaign owner
  (`CHANGE_REQUEST_NOTIFY_OWNER`, off by default).
- Admin > Cambios orders by the latest lifecycle change so a reopened request
  is no longer pushed below the list cut.

### Added

- Campaign cards show how many client change requests are open and how long
  the oldest has waited.

## [1.1.80] - 2026-09-30

### Fixed

- Hide content hashes stored as technical codes in campaign lists and the song
  drawer header instead of showing them as if they were catalog codes.

## [1.1.79] - 2026-09-30

### Added

- UMG change requests written in free prose are now turned into concrete,
  reviewable lyric changes. The strict parser only understood quoted
  "cambiar X por Y" and converted 4 of 77 instructions in requests
  #112-#131; a model (Gemini 2.5 Pro via Vertex) now reads the comment with
  the numbered lines and proposes rewrites, line splits/joins and timing
  moves. A deterministic validator only offers what the client wrote: any
  word that enters or leaves must be in the comment, the change must fall
  near a cited time, and timing comes from the heard words, never from the
  model. On the 20 requests: 136 applicable changes instead of 4, manual
  items 73 -> 17; where UMG wrote the exact text it wanted, the proposal
  contains it in 86 of 95 items (the operators' saved lyrics: 56). Nothing
  is applied automatically: the admin request panel shows each change with
  the client's words and applies the selected ones. The interpretation runs
  in the background (~1 min, status "interpreting") behind
  `CHANGE_REQUEST_INTERPRETER_ENABLED`; a model failure leaves the request as
  before.

### Fixed

- Revisión rápida no longer proposes a single automatic ear's text as a fix.
  On staging "El Cigarrito" it offered "pito → pido" (Chilean slang) and
  "de a vara → de habara". Measured over 298 approved songs, single-ear
  points were ~1 false alarm per song and, on the 136 UMG change requests,
  found the right place 48 times but the right text only 6. They now read
  "Escuchá este tramo": the line stays as is, the doubtful words are
  underlined, the ear's version goes in the reason, and Enter plays the
  audio instead of applying anything.
- Differences that are the same sound cut differently ("a vara"/"habara")
  are no longer raised unless the official lyrics say so.
- Timing suggestions left the panel (52 alerts, 1 real request); timing is
  reviewed in "Ajustar tiempos".
- When nothing blocks approval, suggestions stay behind "Ver N sugerencias
  (opcional)" instead of taking the main card.

## [1.1.78] - 2026-09-30

### Fixed

- Add a short-lived, exact job allowlist for staging UMG manual review during
  urgent Chile corrections. The existing Argentina campaign preflight bypass
  remains separate; Chile still requires a fresh report and objective checks.

## [1.1.77] - 2026-09-30

### Fixed

- Track the latest change request update through submission, resolution, and
  reopening, and show its date and time in the admin queue.

## [1.1.76] - 2026-09-30

### Added

- Add a static Art Track preset for catalog deliveries: cover on the left,
  title and artist on the right, a blurred cover background, and no waveform.
  Keep the animated waveform preset available as a separate option.
- Expose the preset in single-song uploads, campaigns, and the Art Track editor,
  with high-quality ProRes export and individual campaign master downloads.
- **Revisión rápida** in the lyrics editor: one panel lists everything that
  should be decided before approving, each with a one-click fix, the audio
  of that moment and a preview of how the line will read. Built from the 20
  UMG change requests of 2026-09-29 (136 items, Argentina and Chile), where
  the dominant error was a machine mishearing that passed review untouched.
  Sources, all already stored or cached (no new paid calls):
  - words heard by the machine and the whole-song witness that the lyrics
    lost ("Falta texto", e.g. "dormite ya", the leading "Que");
  - where two independent ears (Gemini without reference, the witness,
    official lyrics) agree against the screen ("Se escucha distinto"),
    with alternatives when they disagree;
  - official lyrics from the campaign sheet, the lrclib cache (fetched in
    the background when missing) or pasted by the operator, used only for
    comparison;
  - corrections already made in other songs of the same artist;
  - UMG style rules: question marks on non-questions and exclamations,
    title spelling, inconsistent accents, joined words and missing spaces,
    a lonely word on screen;
  - a chorus corrected in only some of its repetitions (suggestion, since
    the corrected copy may itself carry a typo).
  Identical fixes are grouped ("se corrigen juntas" across every chorus).
  Only points with two agreeing sources or an objective rule block
  approval (409 `lyric_review_pending` on /generate, /edit and campaign
  lyric approval); single-source points are non-blocking suggestions.
  Keyboard: A apply, N keep, E listen, J/K move. Decisions are stored on
  the line (`qa_dismissed`). Songs where the ears fail are flagged as
  difficult. Backtest: 102 of the 136 requested changes had a point in the
  panel; over 313 approved staging songs 77 % would have no blocking point
  (p90 2, max 5).
- `docs/UMG_GUIA_ESTILO_LETRAS.md`: UMG lyric style guide derived from the
  131 portal change requests, also reachable from the panel.

- **Campañas as a pipeline**: every campaign screen counts the same unit
  (the song) with one stage per song — Audio, Letra, Lista, Generando,
  QC video, Aprobada, Entregada (+ Atención, Descartadas) — from a new
  read-only `GET /batch/campaigns/{id}/pipeline`; the campaign list carries
  the same counts through bulk queries. Variants never add songs and
  "Entregada" is decided by the current cut published in a portal.
- Campaign workspace: pipeline bar, one song table with one primary action
  per row, song drawer (history, versions, portal, metadata), floating bulk
  bar (generate, send, assign style, discard/restore, retry), QC focus
  player with "Aprobar y siguiente" and keyboard shortcuts, 3-step creation
  wizard, browser folder upload (resumable, SHA-256 dedup, CSV metadata),
  visual style editor and a settings tab (general, upload, style, contract,
  activity). Snapshots are cached between tabs and cleared on logout.
- `/admin/cola` now opens the campaign's lyric stage ("Revisión de letras").

### Fixed

- Preserve the legal `℗` mark when a selected font lacks the glyph, and keep
  compatible frame rates on the fast ProRes conversion path.

- Applying a change request whose quote is only part of the line no longer
  overwrites the whole line; only the quoted span is replaced ("…se fundió,
  dormite ya", "Que hace un año atrás").

### Changed (adversarial review, 2026-09-30)

- Review panel redesigned for zero-mouse review: one card at a time with a
  word diff (added in green, removed struck through, punctuation-only
  changes marked per sign), Enter/⌫/1–3/E/J/K/M/Z/? keys that never leak to
  the editor's own shortcuts, optional auto-listen, the lyric line of the
  active point highlighted (and flashed green after applying), undo that
  brings the point back, a failed fix that stays visible instead of
  vanishing, and an "Aprobar" button that turns into "Faltan N · Revisar".
- Visual pass: the panel follows the Genly design system (neutral surfaces,
  violet only for the primary action, green/red only for what enters and
  leaves the line, one progress bar); shortcuts, compared sources and the
  UMG guide live behind "?". Official lyrics enter through a single dialog
  shared with "Pegar letra oficial", with two explicit outcomes: Comparar
  (nothing changes) or Reemplazar y re-sincronizar.
- Fixes are applied by line identity and word position: correcting one
  repetition in a line no longer changes the other, a stale point never
  lands on a neighbouring line, merges keep word timings, chorus copies
  keep their punctuation.
- Precision: official-lyrics veto on sound-alike ears, phonetic
  corroboration, spelling-only differences only with the official lyrics,
  real questions and legitimate accent pairs no longer flagged,
  question/orphan points keyed by line, stable dismissal keys, NFC input.
  New suggestions: line breaks like the official lyrics and timing (a line
  that leaves before its last sung word).
- Safety and performance: bounded alignment (a 400-line repetitive song
  went from 45 s to under 1 s), review computed outside row locks and off
  the event loop and cached by content, lrclib fetched without holding a
  DB connection (max 2 at a time, own cache namespace) and never for batch
  campaigns (audio-only rule), correction memory scoped to the tenant,
  review reads in a savepoint, official-lyrics paste recorded as a product
  event.
- Change requests: a partial client quote replaces only its span, but a
  quote that only drops words (or matches the whole line) still replaces
  the line; leading ¿¡ and trailing punctuation are kept.

### Configuration

- `LYRIC_REVIEW_MODE`: `enforce` (default), `observe` (show without
  blocking) or `off`.
- `LYRIC_REVIEW_ENFORCE_TENANTS`: comma-separated tenants where approval is
  blocked; when unset, only batch campaigns block and everything else shows
  the panel without blocking.
- `LYRIC_REVIEW_FETCH_OFFICIAL`: `1` (default) fetches missing official
  lyrics from lrclib in the background; `0` disables it.

## [1.1.75] - 2026-09-30

### Fixed

- Return the live UMG approval gate from the job status endpoint, so an
  authorized campaign-scoped staging bypass is reflected in the review UI.
- Label the temporary preflight bypass clearly and hide stale-cut findings
  while preserving the independent lyric, file, and ProRes gates.

## [1.1.74] - 2026-09-30

### Changed

- Add a temporary, staging-only UMG preflight bypass requiring the existing
  exact-campaign allowlist and UTC expiry. The bypass is separately switched,
  audited at approval and publication, and leaves independent language,
  required-file and ProRes checks in place.

## [1.1.73] - 2026-09-29

### Added

- Preserve the private transcription snapshot before any automatic lyric or
  timing repair and let an operator undo the repair while the song remains
  untouched. The undo is versioned, reanalyzed, and excluded from human
  correction training data. The editor refreshes quality after undo instead
  of showing windows from the replaced version, and records undo usage.

### Safety

- Automatic repair still requires its existing signed acoustic calibration
  authorization and remains disabled until that evidence is available.

## [1.1.72] - 2026-09-29

### Changed

- Add a temporary, campaign-allowlisted staging exception for generic UMG
  REVIEW/NOT_RUN signoffs. Fresh QC, objective blocking failures, language
  review, render assets and ProRes freshness remain enforced; each bypass is
  recorded in approval and delivery audit events.

## [1.1.71] - 2026-09-29

### Fixed

- Refresh UMG delivery QC automatically when ProRes configuration changes its
  input fingerprint, then continue publication when the same reviewed render
  still passes. A changed or failing render returns the operator to the exact
  check that needs attention.

## [1.1.70] - 2026-09-28

### Fixed

- Keep the UMG publish confirmation visible when a follow-up request-list
  refresh fails, show live publish progress, and allow operators to reconcile
  an uncertain response against the exact change request before retrying.

## [1.1.69] - 2026-09-28

### Fixed

- Treat aliases of one recognition provider as one evidence family for lyric
  auto-repair. Optional candidate-provider errors now abstain without changing
  the original transcription verdict.

### Added

- Add a private, read-only Agus calibration queue with audio/checkpoint
  verification, blind clip review, controls and separate diagnostic handling
  for inserted or deleted lines. Operator edits remain hints, never gold labels
  or permission for automatic changes.

## [1.1.68] - 2026-09-28

### Fixed

- Reject LRCLIB results and cached lyrics whose title does not match the
  requested song, including the incident where "Hoy" selected "Hoy Es Adios".
- Require independent audio evidence before external lyrics can replace
  transcription, including the legacy fallback and gap-driven re-fetch paths.
- Keep live recordings on audio-owned structure when catalogue attestation is
  local-only, regardless of live policy switch settings.
- Log the selected catalogue record and audio/catalogue durations for future
  incident diagnosis.

## [1.1.67] - 2026-09-28

### Added

- Add a pre-editor lyric and timing auto-repair path with local-only candidate
  contracts, per-action signed calibration authorization, stale audio/segment
  guards, and a concise editor summary. Automatic changes remain disabled
  until an independently calibrated authorization is configured.

## [1.1.66] - 2026-09-28

### Fixed
- Preserve job state in UMG preflight refreshes so a completed analysis can satisfy the current-render readiness gate.
- Keep the refresh action available whenever the UMG gate requires a fresh preflight.

## [1.1.65] - 2026-09-28

### Fixed
- Keep UMG publication unavailable until the current render has a valid preflight, and send the operator directly to the required review.

## [1.1.64] - 2026-09-27

### Fixed
- Replace eight individual UMG checklist signatures with one audited review of the exact current render; explain publication blockers and distinguish unverified OCR from a pass.

## [1.1.63] - 2026-09-27

### Fixed
- Route UMG publication QC blocks to the current video's review checklist and return to the same change request afterward.

## [1.1.62] - 2026-09-18

### Fixed
- Corrected background variants replace the unique ancestor delivery with an open request in the chosen portal, retaining the delivery/request identity and archiving duplicate portal rows without deleting videos or files.
- Campaign publication releases transactions during large media copies and rechecks approval/publication identity before committing, matching the individual publisher; publication revisions increment only once.
- Clarify variant replacement in the publication picker and retain the current portal as the default destination when updating.

## [1.1.61] - 2026-09-18

### Fixed

- Release database transactions while copying large portal files, then
  revalidate the approved cut and destination before publishing atomically.
- Preserve legacy portal files without holding idle database locks, and
  never replace a publication completed concurrently by another operator.

## [1.1.60] - 2026-09-18

### Fixed

- Unify UMG correction review, exact-revision render approval and explicit
  publication from the editor and Changes. Expose manual resolution clearly.
- Pin published portal files independently from new renders, with an additive
  deliveries schema update and fail-closed publication copies.
- Reconcile campaign publication progress, refresh history after completion,
  and resolve older requests when a corrected cut is published.
- Allow platform administrators to regenerate approved backgrounds from the
  editor, retaining scene, permission and publication safeguards.

## [1.1.59] - 2026-09-17

### Fixed

- Verify saved UMG corrections across regenerated editor-local line IDs by
  falling back to unique unchanged timing. Do not match another chorus by text
  alone or accept ambiguous line timings as proof of an applied correction.

## [1.1.58] - 2026-09-17

### Fixed

- Isolate the remaining processing-job reaper contract test from the advisory
  lock held by lifespan daemons in the full suite; retain row-state assertions.
- Keep request analysis accessible beside the original comment even when a
  professional master is pending; do not mark unanalysed request steps complete.
- Keep UMG preview playback running when polling renews signed media URLs;
  reload only for a new object/render and expose an explicit media retry.
- Prepare configured ProRes masters with their saved format without invoking
  publication or requiring a pending-review render to be approved first.
  Show persistent acknowledgement and errors beside the action button.
- Keep saved-proposal details available and compare them against the current
  server lyric. Distinguish saved text from rendered video, and allow a fresh
  analysis when the saved text no longer matches the requested correction.

## [1.1.57] - 2026-09-17

### Fixed

- Recover applied UMG proposals from existing request-only editor links, so
  saved corrections can be approved without changing their text again.
  Validate the request, job and saved revision before enabling that render.
- Open the latest saved lyric correction instead of an older approved version.
  Reloading and approving now preserves the corrected phrase in the render
  payload; browser regressions cover both legacy and durable editors.

## [1.1.56] - 2026-09-17

### Fixed

- Preserve the exact applied UMG proposal when opening the lyric editor after
  reloading the change-request queue, so reviewing an already-saved correction
  triggers the intended re-render instead of reporting "No cambiaste nada".
- Let legacy UMG deliveries configure and regenerate their professional ProRes
  master while the completed video is in `pending_review`, while continuing to
  reject jobs that are still rendering.

## [1.1.55] - 2026-09-17

### Added

- Turn Cambios UMG into a dedicated full-width review workspace with a
  persistent request queue, video and timestamp context, editable diff,
  autosave status, workflow progress and a fixed primary action.

### Fixed

- Render a UMG lyric proposal that was already saved before opening the
  editor, even when there is no additional browser-side diff.
- Validate the exact request and applied proposal used to enqueue a render,
  make retries idempotent, and preserve that provenance in the render outbox.
- Return operators to the exact UMG request after submitting or completing a
  render instead of reopening the lyric editor without context.

## [1.1.54] - 2026-09-16

### Added

- Let operators regenerate visual backgrounds directly from a UMG change
  request, with an editable prompt and explicit preview before starting the
  existing re-render flow.
- Let legacy UMG deliveries restore their missing ProRes configuration from
  the change-request card, then prepare the professional master and refresh
  publication status automatically.

### Changed

- Parse multi-line UMG instructions as one reviewable request and preserve
  continuation text instead of dropping it after the first timestamp.
- Make delivery preflight findings concise and non-blocking unless an actual
  enforced approval gate fails.

### Fixed

- Always open post-render lyric edits from the latest approved revision, even
  when a newer unapproved autosave exists on the server.
- Archive incompatible browser drafts without blocking the editor behind a
  technical recovery dialog.
- Enable publishing corrected legacy deliveries after a real re-render; the
  new publication advances the revision, clears the old client approval and
  resolves the associated request. Failed renders remain blocked.

## [1.1.53] - 2026-09-16

### Added

- Turn UMG requests for a complete phrase on one screen into reviewable
  structural proposals when consecutive lyric fragments exactly match the
  client-supplied phrase and timestamps.
- Add a direct background-editor action to visual change requests, keeping
  image regeneration behind an explicit operator preview.

### Security

- Require human selection for structural merges, preserve the phrase's outer
  timing boundaries, and leave ambiguous or non-exact matches manual.
- Recalculate pending proposals created by an older parser without rewriting
  already applied proposal history.

## [1.1.52] - 2026-09-16

### Changed

- Promote UMG change requests to a dedicated, full-width Admin section with a
  visible pending-count badge, so operators can review the original request,
  current lyric and proposed result without competing with the live pipeline.
- Keep the live pipeline focused in the `Ahora` section and isolate editorial
  request data from the health and jobs polling lifecycle.

## [1.1.51] - 2026-09-16

### Added

- Show each change request beside the complete current lyric and a live preview
  of the resulting lyric before applying it. Selected operations and edited
  replacement text update the preview immediately, with changed lines shown
  against their originals and timestamps for context.

### Changed

- Require proposal edits to be saved before application so the reviewed
  preview is exactly the version that will be written.

### Security

- Mark a proposal stale in the read response when its bound lyric revision or
  content hash no longer matches the editor document, preventing an outdated
  contextual preview from being applied.

## [1.1.50] - 2026-09-16

### Added

- Add a revision- and audio-bound assistant for Universal delivery change
  requests. It understands the portal's real `timestamp + corrected lyric`
  lists, explicit replacements, repeated occurrences and terminal-period
  cleanup; operators can review, edit and selectively apply the diff from
  Operación without requiring official lyrics.
- Persist proposal lifecycle, decisions and idempotency in
  `change_request_proposals`, keeping ambiguous timing, structure, background
  and audio instructions review-only. Applying a proposal does not resolve the
  customer request: the existing re-render and publish step remains the only
  automatic closure point.
- Surface reference-free Delivery QC review signals for fragmented lyric
  cards, inconsistent near-repetitions and cards ending before their final
  stored word timestamp.

### Security

- Bind every proposal to the external request hash, editor revision and
  segment/audio identities; reject stale or conflicting writes and keep raw
  lyric text out of product analytics. Both analysis and application remain
  independently kill-switchable.

## [1.1.49] - 2026-09-16

### Fixed

- Refuse an on-demand ProRes preparation when the enterprise queue already
  has work waiting. That endpoint enqueues a multi-GB ffmpeg onto the same
  queue that serves client renders, and does it with the queue-depth guard
  deliberately bypassed — right for one human click waiting on a file, wrong
  for an avalanche. Measured on 2026-09-16 there are 178 missing files across
  both portals, so 178 buttons one click away, with production's rate limiter
  not throttling anything. Falls open when the queue cannot be read: a
  monitoring problem must not stop a client from asking for their file.

## [1.1.48] - 2026-09-16

### Fixed

- Bring the three portal commits production has been running into staging:
  on-demand ProRes preparation from the portal, its cross-environment variant
  for deliveries published from staging into the shared production portal,
  and the per-portal listing cache separation. Staging was a regression
  against production — promoting it would have removed features the client
  uses today, and the portal's "descargar" button on a missing ProRes would
  have started answering 404.

## [1.1.47] - 2026-09-16

### Fixed

- Build the delivery fingerprint from evidence that a render finished, not
  from its inputs. Touching `segments_revision`, `render_params` or
  `umg_spec` without re-rendering moved it, and publishing then cleared the
  client's approval and auto-closed their open change requests over a video
  nobody touched — reproduced on 29 rows. Conversely `/retry` and
  `edit_art_track` re-render from scratch and touch none of those, so a whole
  correction was reported as "the same cut". `completed_at` separates them.
- Catch a `/retry` in the ProRes gate. Those paths never archive the previous
  deliverables, so the staleness rule saw nothing and the pre-retry broadcast
  master could be published beside the new MP4 — the 2026-08-03 incident
  through another door. The publish path and the admin panel now also prove a
  re-render by comparing the render's completion against the publication.
- Write the freshness columns when publishing in bulk. Every row published by
  a campaign was born with no fingerprint, so drift detection was dead on
  exactly the rows the campaign view lists, and a campaign re-publish never
  cleared the "applying changes" flag.
- Drop `force=True` from the bulk ProRes prewarm. It deliberately bypasses the
  queue-depth guard, and this path can publish up to 500 songs at once — a
  thousand multi-GB transcodes ahead of every client render on the same queue.
  The portal's on-demand button, which is a human click, keeps it.

### Improved

- Tell a ProRes that is generated on demand from a file nothing will create.
  The daily audit was about to report 28 "phantoms" for a state the product
  chose on purpose, and an alert that cries without reason stops being read.
- Stop the audit from reporting a green day when it failed entirely or
  checked zero objects, always write its metrics so "clean" is
  distinguishable from "never ran", order the rows it truncates, and stop
  re-running the whole ~1000-object pass on every API deploy.

## [1.1.46] - 2026-09-16

### Fixed

- Identify the portal scope in `GET /api/deliveries/items`. The Chile portal
  fails closed when the listing does not say which portal it is for — by
  design, so umgchile.genly.pro can never render a stale backend's global
  listing — and production already returned the field while staging did not.
  Promoting staging would therefore have shown the client zero deliveries and
  an error. Verified live before and after.

## [1.1.45] - 2026-09-15

### Fixed

- Give the operator a timing instead of "No se pudo re-sincronizar" when every
  aligner declines a legitimately hard recording. Staging job `18dc85ecd8d6`
  ("Navidad de Aimogasta", 2026-09-15): the pasted 40-line official lyric was
  rejected by local CTC (median word score 0.29 < 0.30), by the hosted
  aligner, and by Whisper-DP (23 of 40 lines guessed by interpolation), so
  the operator got a generic failure and neither the text nor the timing was
  saved. Replaying the declined CTC candidate against an independent aligner
  confirmed the 0.30 floor was right — 23 of its 40 lines were off by more
  than 0.5 s and one run landed 13-18 s late — so the cascade gained a fourth,
  genuinely independent stage instead of a looser threshold: local Whisper
  **forced** alignment (stable-ts), which constrains the decoder to the
  operator's text, runs on CPU in ~5 s, costs nothing per call and
  interpolates no line. On that job it timed all 40 lines with zero crammed
  lines and flagged the 10 least confident for review. It runs only after the
  three existing engines have declined, and every shared guard still applies:
  the same `_safe_alignment` verdict, the same crammed-line guard, the same
  fail-closed ending. Two negative controls over the same audio still decline
  — another song's lyric (Color Esperanza) and the same lyric duplicated to
  80 lines. Kill switch: `ANCHOR_LOCAL_ALIGN_ENABLED=0`.

## [1.1.45] - 2026-09-15

### Added

- Audit what the portal promises, once a day, in the reaper's single-runner
  cycle. Two classes of failure were invisible until someone asked about
  something else: a row advertising a file that is not in R2 (28 of 34 Chile
  deliveries on 2026-09-15), and a delivery whose render changed after it was
  published. It only reports — repairing a deliverable is always a decision
  with a human in it, because the row can lie in both directions. Rows with
  no fingerprint and jobs owned by another environment are counted as
  unevaluable rather than flagged, and an R2 network failure is never
  reported as a missing file.

### Improved

- Show the published version, the in-flight state and "atendido en la versión
  N" on the client portal, and make a missing ProRes read as the download it
  is — clicking it generates the file and then starts the download, instead of
  asking for a second click three minutes later.

## [1.1.44] - 2026-09-15

### Fixed

- Stop the bulk campaign publish from promising a ProRes that nothing will
  create. It listed both `.mov` deliverables in `file_types` without checking
  them, on the assumption that the portal materialises ProRes on first
  download — it does not: the portal signs the deterministic R2 key and never
  goes through `ensure_prores_exists`. Measured on the Chile portal on
  2026-09-15: 28 of 34 active deliveries were offering UMG a "ProRes Master
  (broadcast)" that does not exist in R2. A job without `umg_spec` cannot
  produce one, so it is now published as a partial delivery instead; a job
  with a spec gets the transcode queued so the file actually appears.

## [1.1.43] - 2026-09-15

### Fixed

- Stop renaming a delivery when it is re-published. The default label counts
  the active deliveries for that song and the row being updated counted
  itself, so shipping a correction rebaptised "Campaña" as "Opción 2" — a
  second option that does not exist — on the client's screen. An explicit
  label still wins, and a genuinely new delivery of the same song still gets
  "Opción N".
- Read the ProRes obligation from the delivery's own `file_types` instead of
  the job's profile columns. A job can carry `delivery_profile="youtube"` and
  `umg_spec` as JSON `null` — which is not SQL NULL, so `umg_spec IS NOT NULL`
  returns true and misleads every diagnostic query — and still have a
  published broadcast master. In that shape the freshness check found nothing
  and the portal kept serving a pre-edit master.
- Say what is actually wrong when a stale master has no ProRes spec, instead
  of "this video was generated for YouTube only" about a video the client
  already received as a delivery.

## [1.1.42] - 2026-09-15

### Fixed

- Refuse to publish a delivery while its broadcast master is still the
  pre-edit cut. The portal signs the deterministic R2 key, where an edit
  leaves the old `.mov` answering a HEAD until the asynchronous re-transcode
  overwrites it, so the existence check passed and Universal could download
  a stale ProRes master beside the corrected MP4. The gate now reads the
  job's tracked keys and force-queues the missing master instead.
- Take a portal approval down when new content is published over it. The
  client kept seeing their own green "approved" pill, and no Approve button,
  on a version they had never reviewed.
- Invalidate the portal's cached file size when the published content
  changes. It has a 30-day TTL, so a re-render advertised the previous
  file's weight — the one clue the client had that anything had changed.

### Improved

- Track publication revision, render fingerprint and in-flight state per
  delivery, and expose them to the portal: a re-send of the same cut is now
  distinguishable from a new version, and a re-render in progress no longer
  presents the download as final.
- Close a change request by publishing the correction that answers it,
  recording which revision did so. Resolving by hand stays available for
  what is answered without a re-render, and is labelled as such.
- Show each change request's real publication state in the admin, with
  "editar letra" and "publicar actualización" on the card. The three steps
  of a correction used to be spread across three screens with nothing
  connecting them.
- Flag campaign videos whose portal publication is outdated, with a filter
  for them: a corrected video that was never re-published looked identical
  to one that was.

## [1.1.41] - 2026-09-15

### Improved

- Show actual Argentina/Chile portal publication badges and pending customer
  change-request counts in campaign video history, including videos being edited.
- Filter sent and unsent videos alongside search and approval status; preserve
  the filter when opening the existing lyrics editor and returning to the campaign.
- Read active publications from the portal database, excluding removed deliveries
  and unrelated tenants instead of treating approval as proof of delivery.

- Let platform administrators read the delivery operations they created for
  another campaign tenant, preserving ordinary tenant isolation.

## [1.1.40] - 2026-09-15

### Improved

- Make the campaign workflow explicit: lyrics, video generation, video review,
  and deliverables, preserving search and navigation context between steps.
- Search campaign songs by title, artist, code, or filename regardless of
  accents and word order; keep bulk actions within the filtered selection.
- Approve and advance inside the campaign player, and track portal deliveries
  with visible errors and stable retry identifiers.
- Paginate large review queues, adapt rows and dialogs to mobile, and correct
  art-track delivery previews and their result messages.

## [1.1.39] - 2026-09-15

### Fixed

- Explain pasted-lyric differences as a comparison with editor text, without
  presenting transcript overlap as proof of accuracy against the recording.
- Accept identical normalized lyrics with different line breaks without an
  unnecessary structure confirmation; retain guards for unmatched passages.
- Show a blocking progress dialog throughout lyric re-synchronization and
  delayed-response recovery, restoring editor interaction on completion or error.

## [1.1.38] - 2026-09-15

### Added

- Add 1×, 1.5× and 2× playback speeds to the lyrics editor audio toolbar,
  preserving pitch and lyric timestamps while reviewing the advanced timeline.
- Keep the selected speed across pauses and audio-source renewals, with
  keyboard-accessible controls in Spanish, English and Portuguese.

## [1.1.37] - 2026-09-15

### Fixed

- Require material saves paired with active-editor activity before identifying
  saved human changes; automatic saves no longer inflate that filter.
- Show saved human changes inside pending songs and explain the campaign total
  as pending plus approved plus discarded, preserving existing review links.

## [1.1.36] - 2026-09-15

### Fixed

- Enforce Veo Lite for every new video background, including static shots,
  previews, scenes and edits; remove Fast and environment model overrides.
- Apply the Lite policy to older campaign assignments for future generation,
  preserving the original requested model in new receipts and historical audit.
- Bind preview caches and model disclosures to Lite; restrict generation tools
  to the same policy and remove the campaign model selector.

## [1.1.32] - 2026-09-15

### Fixed

- Recover missing campaign audio references only from the validated immutable
  full-audio machine snapshot bound to the same recording and revision, so
  legacy quality replays cannot leave an otherwise reviewed song blocked.
- Show the specific audio-reference rejection during campaign approval and
  reserve automatic revision retries for real editor conflicts.

## [1.1.31] - 2026-09-15

### Fixed

- Explain when campaign generation reaches the render or final-review capacity
  limit, stop further submissions, and keep unsent songs selected for retry.
- Show each failed song's rejection reason and preserve submission results
  when refreshing campaign status fails.

## [1.1.30] - 2026-09-15

### Fixed

- Canonicalize re-anchored timestamps before persisting and scheduling quality
  analysis, so real aligner precision cannot leave quality checks waiting on
  a snapshot hash that differs from the editor's saved revision.

## [1.1.29] - 2026-09-15

### Fixed

- Bind quality checks to the new re-anchored revision and atomically queue
  their reanalysis, preserving recovery if queue publication is delayed.
- Refresh quality warnings after re-anchoring or pasting lyrics, including
  recovered requests, without overwriting edits made while checks run.
- Avoid presenting per-line alignment flags as the total quality review count
  in successful re-anchor and paste notifications.

## [1.1.28] - 2026-09-14

### Fixed

- Preserve list and mapping evidence from delivery detectors when building
  final-render checks, so real findings no longer prevent fresh QC reports
  from being saved after rendering or editing a video.

## [1.1.27] - 2026-09-14

### Fixed

- Show each delivery preflight check as `PASS`, `FAIL`, `REVIEW` or `NOT_RUN`.
- Keep generic reviewer reminders visible without treating them as failed
  videos, and block approval only for objective detector failures with
  evidence.
- Make technical and metadata mismatches deterministic blocking failures and
  expose accurate failure/review counters to the operator.

## [1.1.26] - 2026-09-14

### Fixed

- Allow operators to refresh stale Delivery QC reports from existing rendered
  campaign videos before approval, and show structured approval errors as clear
  actionable messages instead of `[object Object]`.
- Accept the standard artist-plus-title title card in metadata and OCR checks
  without weakening detection of title suffix mismatches.

## [1.1.25] - 2026-09-13

### Fixed

- Add opt-in prospective capture eligibility for first campaign transcriptions,
  excluding technical smokes, previous outputs and existing editor documents
  before reserving evidence slots. Preserve bounded private checkpoints across
  retries independently of human document persistence. The association repair
  remains disabled pending exact baseline replay and full-document evaluation.

## [1.1.24] - 2026-09-12

### Fixed

- Resolve adjacent connector cascades at a caption boundary in one bounded,
  idempotent pass, so phrases such as `y en / Mi corazón` and
  `a mi / Alrededor` cannot require a second processing run. Segment count,
  lexical content, word order, and every approved start/end value remain exact.

## [1.1.23] - 2026-09-11

### Fixed

- Keep short Spanish connectors and articles with the phrase that follows when
  word timestamps prove they sit at the next caption boundary, without changing
  segment count or any approved start/end value.
- Stop adding prose-style full stops to lyric caption endings and remove a
  single terminal period deterministically while preserving questions,
  exclamations, ellipses, vocabulary, word order, and timing.

## [1.1.22] - 2026-09-11

### Changed

- Replace oversized campaign video cards with a searchable, paginated compact
  list. Load one medium-sized player on demand and expose approval, editing,
  detail, and delivery actions from each row.

### Fixed

- Show immediate, live progress while a campaign submits multiple video jobs,
  including the current song, submitted count, and an explicit duplicate-click
  warning instead of leaving a disabled confirmation modal that appears inert.
- Renew the exact lyric-and-timing attestation before re-rendering a campaign
  correction, preserve the existing final-review state between requests, and
  let that re-render reuse its own bounded review slot.

## [1.1.21] - 2026-09-11

### Changed

- Simplify the campaign style/background workspace around the daily workflow:
  show status totals, filter ready/pending/generating/approved songs, select only
  approved lyrics in one action, and keep the generation action above the table.
- Collapse contractual style distribution and advanced visual controls until an
  operator explicitly opens them, while retaining the complete audited workflow.

### Fixed

- Exclude discarded songs from the ready-to-generate bulk selection and display
  the number of selected songs that are actually eligible before confirmation.

## [1.1.20] - 2026-09-11

### Added

- Build lyric-inspired backgrounds from a lyric-only semantic pass whose visual
  anchors must cite the supplied song, then compose a detailed 240–320 word
  provider prompt around those verified anchors.
- Check generated background frames for readable text, logos, black bars,
  unstable lighting and scene changes before accepting them for lyric videos.

### Fixed

- Keep the API and rendering workers in one lyric-anchor rollout mode, reject
  invented or partial-word anchor evidence, and retain a safe legacy fallback
  when lyric analysis is unavailable.

## [1.1.19] - 2026-09-11

### Fixed

- Separate local draft recovery from server save errors. Compare browser copies
  before removing them, require an explicit recovery/discard choice for different
  content, and preserve unreadable copies without changing server approval.
  Copies that would change during normalization are retained, including zero or
  sub-minimum durations that would otherwise falsely match the server.

## [1.1.18] - 2026-09-11

### Added

- Opt-in, expiring staging capture for six ordinary transcriptions: processed
  reconciliation inputs, route/audio/code/config identity, and subsequent
  cleanup and presentation evidence in the existing private machine snapshot.
  Includes an offline baseline-first replay tool. The word-association behavior
  candidate remains disabled; no extra transcription is scheduled.

## [1.1.17] - 2026-09-11

### Fixed

- Open approved campaign lyrics directly in the transcription editor, even before a video exists; preserve the approved-list return context and keep final-video navigation separate.
- Return an approved, unrendered campaign song to human review when its transcript actually changes. Keep unchanged saves approved, retain the previous approval in the audit/history, and allow approval of the corrected revision.

## [1.1.16] - 2026-09-11

### Fixed

- Let campaign reviewers split a lyric line at the text caret with Enter. When
  word-level timing is available, both new lines retain the original word
  timestamps so reviewers can regroup poorly segmented phrases without
  retiming the song.

## [1.1.15] - 2026-09-10

### Fixed

- Print the complete campaign contract report on white pages without clipping it inside the application layout; preserve normal printing on other screens.

## [1.1.14] - 2026-09-10

### Added

- Campaign creative workspace: select songs across pages and assign complete styles or individual visual fields by percentage/count. Preview a stable allocation, preserve pinned exceptions, record rounding and undo the latest safe assignment.
- Versioned contractual groups for fixed photo plus effect or an explicit Veo Fast/Lite model selected per group, with per-song settings, actor/date/reason, render fingerprints, applied-effect evidence, delivery records and CSV/Excel/print-to-PDF reports.
- Campaign video history includes native generations and related variants. Generation uses the existing human lyric/timing approval and queue protections; saving styles never generates media.

### Fixed

- Keep uploaded photos still when selecting Foto fija, both on the first render and on edits; effects remain independently composited.
- Restore all campaign visual settings in the individual editor, autosave changes with revision checks and flush before approval or switching songs.
- Preserve campaign membership in new variants and keep rendered evidence separate from requested settings.
- Recognize published aliases of already reviewed Python advisories without extending security exceptions or their expiry.

## [1.1.13] - 2026-09-10

### Fixed

- Preserve spreadsheet lyric decisions and published reviewer candidate receipts when background quality analysis finishes. Reviewers retain source outcomes and candidate pointers; existing source checks still reject stale candidates.

## [1.1.12] - 2026-09-10

### Fixed

- Allow operator text corrections that preserve every timestamp when another
  existing line overlaps. Keep source, ownership, structural and approval checks;
  do not silently repair timing or permit a proposal to introduce overlaps.
- Discard stale word timestamps when reviewer suggestions replace text, matching
  the isolated candidate and preserving the need to validate its new word timing.
## [1.1.11] - 2026-09-10

### Added

- Import audio-bound spreadsheet lyrics with batch campaigns. The worker compares each candidate against audio-first recognition before alignment, preserves independent acoustic evidence, and exposes applied, declined, and absent sources to human reviewers. Existing campaigns retain their audio-only behavior.

### Fixed

- Keep whole-song reference alignment disabled when an unsupported passage is hidden by otherwise matching choruses. Local vocabulary reconciliation remains available.

## [1.1.10] - 2026-09-09

### Added

- Add a Borradores campaign tab with saved edits, recent-first ordering, author and save time, searchable songs and a direct resume action. Existing drafts are discoverable; approved and discarded songs are excluded without deleting their edits.

## [1.1.9] - 2026-09-10

### Fixed

- Keep complete audio-derived hypotheses available for discrepancy diagnostics
  and conservative post-pass language resolution when global alignment is rejected.
  Rejection still prohibits copying reference lyrics into the transcript.
- Detect adjacent unexplained repetitive phrases without counting only distinct
  words or diluting a local failure across the whole song. Preserve vocal-only
  adlibs, bilingual references, editorial documents and existing approval resolution.
  These checks detect drift; they do not claim to repair the ASR's wrong words.
- Resolve a pending complete-audio reference before Auto studio recognition so
  the initial language hint is no longer skipped by the parallel batch path.
  Veto the hint for a short foreign verse; never send derived lyrics as a prompt.
  Explicit choices and live Auto keep their existing scheduling. No extra calls.
- Make discrepancy resolution reachable from the approval action and fixed footer.
  Save first, attest the exact saved revision, surface failures and keep the server
  approval gate. Do not approve or alter songs on behalf of reviewers.
- Restrict reference suggestions to unambiguous near-orthographic changes, bind
  them to current stable line IDs and stop proposing unrelated or stale verses.

## [1.1.8] - 2026-09-09

### Fixed

- Keep campaign review URL, editor and audio bound to the selected song when navigating back or switching songs; preserve the campaign return link.
- Load a campaign queue in one request, defer administrative item loading and debounce search.
- Explain review actions and evidence in plain Spanish; expose uncalibrated confidence and remove duplicated navigation.

### Added

- Recoverable campaign discard with reason, actor, timestamp, original status and append-only audit events. Discarded songs stay out of pending review and retain audio and drafts.


## [1.1.6] - 2026-09-09

### Fixed

- Preserve forced-alignment provenance through repeated evidence annotation and
  retain native provider probability with its original meaning, not as CTC score.
- Diagnose internal word gaps with unusable timing support. Display timing as
  unvalidated in the editor without replacing text, retiming or changing approval.
  This release demonstrates preservation and detection, not timing repair.
- Includes the already-served #1306 language/reference discrepancy warning,
  persisted review resolution and server approval gates, and Sentry 2.69.1 pin.
  Version 1.1.5 was reserved for that fix but was not separately released.
- Isolate Playwright's Ubuntu dependency setup from the unrelated Google Chrome
  APT feed, whose inconsistent package index blocked CI; retain all browser gates.

## [1.1.7] - 2026-09-09

### Added

- Add parallel Art Track campaigns for up to 500 audio+cover pairs, with resumable uploads, deterministic/manual association, mandatory human review and durable bulk delivery operations.
- Persist delivery destination with `Delivery.portal_id` and isolate Argentina/Chile portal listings, tokens and publish operations.

## [1.1.4] - 2026-09-09

### Fixed

- Make reviewer cards and pending/approved/all tabs actionable, keep campaign
  counts stable, and restore filters with browser history and editor return.
- Prevent late requests and conflicting status filters from hiding approved
  songs. Show the first queue page promptly and avoid overlapping refreshes.
- Clarify processing, approval, export and reviewer-lock states. Show actionable
  durable-editor load errors with readable retry, job ID and HTTP status while
  keeping editing and approval blocked until the saved revision is loaded.

## [1.1.3] - 2026-09-06

### Fixed

- Approval validates real overlaps without silently imposing a 50 ms gap or
  modifying saved endpoints, including protected lines. Remove the remaining
  mount-time text-length trim outside campaign mode; trimming is explicit only.
- Reconstruct line ownership from contiguous editor history and exact replay
  of audited hold/punctuation migrations. Unknown provenance, human edits,
  locks and approved songs remain protected; publication verifies live history.
- Persist campaign correction-capture intent atomically with approval through
  the existing outbox and idempotent learning queue. Operational observations
  retain version/audio/exposure evidence and distinguish structural changes,
  automatic migrations and endpoint candidates, without training or gold promotion.
- Ignore only four-decimal persistence-equivalent timing noise. Show auxiliary
  reference discrepancies in candidate doubts; preflight PASS is not certification.

## [1.1.2] - 2026-09-06

### Fixed

- Classify inline source URLs in lyric spreadsheets as pointers, never lyric
  text. Preserve raw cells and URLs without fetching linked content.
- Add cache-only Excel-guided phrase reconciliation with dual blind audio
  occurrence evidence, explicit abstentions and protected human revisions.
- Run the existing delivery preflight before and after isolated repair; add
  its high-confidence spelling suggestions through a distinct deterministic
  path, without inventing audio witnesses. Exclude valid "aventuras" and verb
  neighbors from the near-match typo rule.
- Permit immutable candidate generations for the same source through a
  source-checked campaign pointer, retaining legacy reads and prior evidence.
  Publishing a generation never changes an editor document or approval.

## [1.1.1] - 2026-09-06

### Fixed

- Immutable reviewer-candidate R2 writes now sign exactly one create-only
  header on both old and new SDKs. Duplicate signed values previously caused
  `SignatureDoesNotMatch` and blocked campaign publication in staging.
- Preserve conditional creation and source protections; no inference, timing
  automation, document replacement or approval is enabled by this hotfix.

## [1.1.0] - 2026-09-06

### Added

- Campaign-scoped, supervised full-song reviewer candidates in the existing
  campaign and editor workflow, with source-bound coverage, highlighted text
  changes, localized doubts and full audio playback. Publication never approves
  a song or replaces the current editor document.
- Resumable two-family acoustic review, conservative in-flight API accounting,
  bounded recovery and immutable candidate artifacts. Listening and display are
  independently gated; opening a campaign cannot buy another review.
- Opt-in capture of ordinary human timing corrections, preserving their source,
  author and revision. Historical development comparisons are not clean gold.

### Fixed

- Editor autosave now retains local text/timing changes made while an earlier
  save or conflict reconciliation is in flight.
- Local-only reconciliation reuses its exclusively owned evidence inventory.

### Release scope

- Staging only, explicitly allowlisted campaign; no production promotion.
- Automatic timing repair, automatic approval and paid runtime inference remain
  off. Acoustic coverage is not correctness certification or measured time saved.

## [1.0.1] - 2026-09-05

### Fixed

- Offline endpoint evaluation now derives dependency groups from songs,
  artists, related recordings, jobs and audio hashes instead of trusting
  per-line unit IDs. Exploratory confidence uses grouped evidence.
- Control damage is conditioned on actual changes, with conservative grouped
  rare-risk bounds. No-op changes and ambiguous applications cannot inflate
  evidence; different component names do not attest independent model families.
- No runtime timing mutation, training, or automatic promotion is enabled.

## [1.0.0] - 2026-05-22

**Public launch.** First customer: Universal Music Argentina (200 videos/month).
Everything below is the baseline shipping at launch.

### Added — Rotor-grade timing pipeline

- **Audio as the source of truth for timing.** Lyric sources (lrclib, Gemini,
  user-pasted) are treated as text hints; the actual uploaded audio decides where
  each line falls.
- **Forced alignment of known lyrics to the audio** (stable-ts/whisperX via
  Replicate, ±50ms). New `forced_align.py` with drift detection — falls back
  cleanly when the model's tokenisation diverges from the lyric text.
- **Vocal source separation (demucs)** before transcription/alignment. Variant
  `mdx_extra` from arXiv 2506.15514 (WER 47%→28% on lyric transcription).
- **WhisperX for the no-lyrics path** — word-level timestamps (<100ms) when
  lrclib has no entry. Returns per-word stamps that survive editing.
- **lrclib content verification.** Every synced timestamp set is verified by
  slicing 5s of audio at the claimed line start and fuzzy-matching against
  Whisper output. Falls back to plain+Whisper when confidence drops below 0.4.

### Added — Rendering & overlay capabilities

- **libass-based render path** for crisp subtitle compositing at HD/4K with
  consistent kerning across font weights.
- **FX overlay layer** (baked RGB loops, blend=screen, color grade) — adds the
  "overlay-effects" tier UMG reference videos rely on.
- **Karaoke / reveal / pop / glow letter animations** in the wizard.
- **ProRes 4444 + UMG master profile** for delivery to label QC pipelines.

### Added — Wizard / Studio Console

- Multi-step Studio Console wizard for the operator: audio upload → letra →
  efecto → fondo → revisión, with live preview at every step.
- "Eje efecto encima" gallery with side-by-side preview and per-line FX layering.
- Lateral / calm camera motion presets only by default (forward-camera-travel
  causes nausea when overlaid with lyrics — UMG bias policy).

### Added — Hallucination & quality guards

- "Sparse mega-segment" detector in `_detect_hallucination`
  (`dur>30 AND words/dur<0.1`) — catches the case where Whisper emits a single
  long segment with 3 words ("Música de presentación" on the song "El Arbol").
- Gemini-grounded lyric recovery when Whisper output is hallucinated and lrclib
  has no entry — distributes reference lines into the silent gaps using
  librosa VAD anchors.
- Audio compression before Replicate forced-align upload (handles `Broken pipe`
  on long files) with automatic retry.

### Added — SaaS infrastructure

- PostgreSQL-backed jobs/users/billing with concurrent worker pool, per-user
  rate limiting, and admin overrides.
- Stripe subscriptions + per-video billing with overage and concurrency caps.
- Docker + Railway deploy with separate staging and production environments,
  workspace-aware ship workflow, and reaper for stuck jobs.
- Email flows (verification, password reset, video-ready, payment receipts).
- Admin dashboard for operator-driven reviews and re-renders.

### Configuration

New environment flags, all default OFF except where noted:

| Flag | Default | Purpose |
| --- | --- | --- |
| `LRCLIB_VERIFY_ALWAYS` | `1` (ON) | Run lrclib content verification on every synced hit |
| `LRCLIB_VERIFY_THRESHOLD` | `0.4` | Min fuzzy-match confidence to trust lrclib |
| `FORCED_ALIGNER_ENABLED` | `0` | Enable forced alignment of known lyrics |
| `VOCAL_SEP_ENABLED` | `0` | Enable demucs vocal separation |
| `DEMUCS_VARIANT` | `mdx_extra` | Internal demucs checkpoint |
| `WHISPERX_ENABLED` | `0` | Enable whisperX for the no-lyrics path |
| `REPLICATE_API_TOKEN` | — | Required for any of the above Replicate engines |

[1.0.0]: https://github.com/tometh22/VideoLyricsIA/releases/tag/v1.0.0
