# Individual and campaign lyric preview parity

The persisted individual lyric review now uses the same NativeLyricPreview as campaign review. The editor renders it into the wizard column through a portal, alongside the existing audio-player portal. The editor remains the owner of the masked live segments, selected line, audio clock and typography settings. Raw App/store snapshots are never used for the native track. The preview waits for durable hydration; API/renderer failures retain the native retry action.

The initial upload/configuration wizard still offers illustrative mood/movement samples before an editor job exists. The native track verifies lyric composition, cuts, fonts and dimensions; it does not generate or certify backgrounds, effects, title cards or a final video. Existing standalone drag/layout tools are unchanged.

## Readable monitor

Lyric review now shares the desktop workspace between the monitor and the editor instead of capping the monitor at 260 px. Step navigation moves above the two columns. Fullscreen expands the existing monitor and player together; it preserves the audio element and playback position rather than starting another player. The monitor/editor divider supports dragging, arrow keys (Shift for larger changes), Home/End limits and double-click reset. It keeps at least 280 px for the monitor and 400 px for the editor, remembers the chosen proportion locally, and stacks the panels below desktop width or when they cannot both fit. Pointer cancellation restores the previous layout. Fullscreen remains available when the panels are stacked. Resizing never changes the editor document or replaces the audio element.

Selection counts and delete controls reserve stable space so selecting the first timeline line does not move the second click onto another row.

## Validation

The flexible-panel follow-up passes 45 focused frontend checks and 26 browser scenarios covering resizing in both directions, playback/audio identity, no document saves from resizing, reload persistence, keyboard bounds/reset/cancellation, pending text preservation, native parity, timeline interactions, accessibility and responsive layout. The prior CI run exposed three raw-coordinate drag tests targeting the fixed footer after the layout changed; they now reveal and hover their actual handle before measuring its position, retaining all timing/collision assertions.

- Prior parity validation: production build and 59 focused frontend checks passed.
- The size follow-up is integrated with staging 4b25d4877 (1.1.224). Its focused frontend suites pass 94 checks. Chromium covers a monitor at least 400 px wide on a 1440 px desktop and at least 600 px on 1920 px, fullscreen playback with the same audio element and preserved position after exit, stable first-line double-click editing, live native updates and mobile overflow at 390 px. Six additional browser scenarios verify double-click/Enter, Space playback, insertion/deletion, opt-in repetition timings and resizable aligned sidebar rows; ten browser scenarios pass in total.
- Four Chromium scenarios cover individual live edits, switching editing modes, initial hydration privacy, campaign layout, real WASM rendering and retry. They use synthetic API fixtures and bundled fonts.
- Staging documents and original source objects were read without updating customer rows. Four distinct private recordings (126.47–350.85 seconds) cover missing legacy IDs, ten repeated phrase occurrences, 128 lines and one overlapping interval. Their persisted snapshots were composed by the checked-out backend and replayed locally with their original audio, HTTP byte-range support and browser libass. Four replay scenarios passed audio decoding, mid-song playback, preview readiness, local-only typing/save and exact preservation of line count/start/end.
- Real recordings, lyrics, snapshots, tracks and browser evidence are private workspace artifacts; none are committed. All replay writes terminate in a local mock API, never in staging. No AI, transcription, generation, approval, customer save or infrastructure change was performed.

This is functional validation on representative sources, not a human certification of transcription or acoustic alignment. No new release/version reservation or staging deployment is included in this follow-up; assign the release version when publication is coordinated.
