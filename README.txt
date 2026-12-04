============================================================
 LP Ghana AI Studio - 单一统一窗口版
============================================================

本文件夹包含 LP Ghana AI Studio 项目的全部内容，可独立使用。
一个窗口内包含全部面板：实时转写、最近检测、Live display、
Preview、经文浏览器、Queue 和内嵌的 LP Ghana 投影界面。
没有单独的 LP Ghana AI 控制窗口，也没有 1-6 选择菜单。

------------------------------------------------------------
 如何启动
------------------------------------------------------------
 * 双击 launcher.bat —— 唯一启动入口。无选择菜单，一个双击直接
   打开统一 Studio 窗口，并自动启动监听 / 解析 / API / LP Ghana Live。

 * 双击 “LP Ghana AI Studio.exe” —— 桌面上唯一的可执行启动器（约 7 MB）。
   它使用本文件夹内自带的 venv 启动统一 Studio 窗口，无需另外安装
   Python。launcher.bat 会优先使用它。

 * 旧名称 lp_ghana_launcher.bat 和 lpghanaapp.bat 会自动转发到
   launcher.bat。

 * 当前唯一可用的 exe：C:\Users\DELL\Desktop\LP Ghana AI Studio.exe
   —— 使用“分离进程”方式直接启动 pythonw.exe，避免 PyInstaller 启动层
   杀掉子进程。双击它即可打开单一 Studio 窗口。
   旧的 LPGhanaAI_Studio_fixed.exe 已从桌面移走，保存在
   exe_backup_20261119\ 文件夹中（.bak），不再显示或启动。
   launcher.bat 已指向新的正确 exe。
 * 2026-11-19 完整诊断与重建：已清理旧 build/dist，新增可复现的
   LPGhanaAIStudio.spec（仅构建这一个启动器 exe）；修正 LPGhanaAI.spec
   中不存在的 pygments / pyodbc 隐藏导入，并关闭 UPX 以避免大包损坏。

------------------------------------------------------------
 主界面（Lemon Green / Black / White 主题）
------------------------------------------------------------
 顶部：Scriptures / Slides / Songs 标签；右侧状态、输出、主题、
       Studio、Remote、Settings 控制。
 左侧：Scripture browser & search，窄幅竖排（English KJV / Akan Twi
       Twerɛ Kronkron / Akuapem）。
 上方：Live display 与 Preview 两个大横向经文窗格。
 下方：Live transcript + Queue（Queue 在监听器下方）、Recent
       detections、Spoken Scripture detected（经文全文直接显示在列表中）。
 检测到或点击 Present 的经文会自动进入 LP Ghana 的 Live 输出。

------------------------------------------------------------
 文件夹内容
------------------------------------------------------------
 LP Ghana AI Studio.exe  唯一 exe（在桌面根目录）
 exe_backup_20261119\    所有旧/重复 exe 的备份（.bak，不可执行）
 launcher.bat            唯一启动器（无菜单，指向桌面上的唯一 exe）
 lp_ghana_ai_app.py      应用入口：创建 QApplication 并显示 StudioWindow
 lp_ghana_studio.py      统一 Studio 窗口与全部面板
 verse_lookup.py         English / Akan 经文文本读取
 studio_launcher.py      桌面唯一 exe 的源码
 scripture_parser.py     阿肯/特威 + 英文 RapidFuzz 经文解析器
 lp_dispatcher.py        LP Ghana Remote API v2 调度器
 lp_ghana_listener.py    实时 AI 音频监听器（cuda/int8，可回退 CPU/mock）
 lp_ghana_unified.py     统一编排层：监听 -> 解析 -> LP Ghana Live
 lp_ghana_embed.py       把 LP Ghana/OpenLP 主窗口内嵌到 Studio 的 Slides 页
 run_lp_ghana_ai.py      旧版 MasterPipeline 独立 CLI（Studio 不再使用）
 LPGhanaAI.spec          全量冻结包打包配置（保留供以后重建）
 launcher / *.bat        其它旧名称启动器均转发到 launcher.bat
 lp_ghana_src\           LP Ghana（OpenLP 分支）完整源码
 venv\                   Python 虚拟环境（启动器使用）
 data\                   English/Akan Bible 数据
 legacy_launchers\       旧桌面启动器（历史参考）

------------------------------------------------------------
 编码与安全
------------------------------------------------------------
 入口点已设置 PYTHONIOENCODING=utf-8、PYTHONUTF8=1，并对
 sys.stdout / sys.stderr 做 UTF-8 reconfigure，Twi 字符（ɛ, ɔ）
 不会导致 Windows 控制台编码错误。

============================================================

2026-11-19 17:48 修复记录：桌面启动器曾因 CArchive 拼接损坏报 VCRUNTIME.dll 提取失败，现已替换为已验证的干净启动器（22 条目/0 损坏，SHA256 a5993c513be0591bb66ea82b41d28837534f434d5377bc128f833f15c2ddda9e），并同步了今日修复后的源码。损坏文件与旧源码备份在 exe_backup_20261119_1734\。

PERMANENT FIX 18:29: Use the Desktop shortcut "LP Ghana AI Studio" (arrow icon). It launches the clean exe inside LP Ghana AI\LP Ghana AI Studio.exe. Do NOT use the hidden old root exe; it is corrupt and locked. The in-folder exe stays clean after launch.

18:33 FIX: Disabled OpenLP PowerPoint COM probe in lp_ghana_src/openlp/plugins/presentations/lib/powerpointcontroller.py. This was launching the broken Microsoft Office install and showing modal error 0x426-0x0, which froze the Studio. No Office dialog/process now on startup.

FINAL LAUNCH METHOD (updated 2026-11-20 14:35): The only Desktop launcher is "LP Ghana AI Studio.lnk". It starts venv\Scripts\pythonw.exe with lp_ghana_ai_app.py --unified-all directly - no PyInstaller app exe. The extra VBS/script shortcut, the old exe and the shortcut backup were moved to LP Ghana AI\desktop_launcher_backup_20261120_1432 (nothing deleted). OpenLP embedding is disabled by default (safe mode) because QtWebEngine/MainWindow construction hard-crashes here; set LP_GHANA_FORCE_EMBED=1 only when that is fixed. Diagnostics: studio_app_started.log, studio_heartbeat.log, embed_stage.log, studio_fatal.log in LP Ghana AI\.

20:30 SCRIPTURE DISPLAY FIX: Scripture now renders as large bold text that fills Preview, Live display and Main output, with reference and passage centred. Subscript/superscript markup (<sup>, <sub>, {su}, {sb}) is stripped instead of shrinking the passage. The OpenLP projection theme default is now 64pt bold and its CSS no longer reduces sup/sub to 50%. Verified with 15/15 tests and on-screen capture; restart the app to apply.

20:44 AUTO-FIT: Each scripture pane now uses ScriptureBrowser, which picks the largest font size (10-64pt) at which the complete verse fits the pane, and re-fits when the window is resized. Preview, Live display and Main output always show a whole verse at once instead of clipping it. Pane stretch ratios were widened for Live display, Main output and Preview so the fitted font stays readable. 16/16 tests pass.

21:37 FOUR FIXES: (1) Whisper default changed from large-v3 to small (fully cached 483MB); select_whisper_model() detects locally cached weights and falls back from large-v3 to small instead of starting a ~3GB download. Set LP_GHANA_UNIFIED_ALLOW_MODEL_DOWNLOAD=1 to force a download. (2) Next/Previous now build one slide per verse for ranges, update the local pane instantly, and move LP Ghana's live slide via a background thread with auth retry. (3) Preview button now auto-selects the first verse after the chapter loads, so it always stages something. (4) Push to live is non-blocking: StudioActionWorker runs the projector off-thread with a 1.5s timeout and no extra verification round-trip; the passage appears immediately. 18/18 tests pass.

22:05 SPOKEN VERSES WINDOW: New "Spoken verses" tab detects Bible text quoted without a reference (e.g. "go to the ant you sluggard" -> Proverbs 6:6) by fuzzy-matching speech against the bundled KJV/Akan data. Matching is local, token-prefiltered and score-gated; ordinary speech does not match. Detections emit an UNQUOTED event and are shown in the dedicated tab with the full verse and reference, staged only - they never auto-project to Live. Use "Preview" to stage in the main Preview pane or "Live" to push manually. 20/20 tests pass.

22:14 INLINE LAYOUT: Moved the spoken-Scripture section from its own tab into the Scriptures tab as a dedicated bottom section (list left, full verse right). Tabs are back to three: Scriptures / Slides / Songs. Verses remain staged-only with "Live" for manual push. 20/20 tests pass.

22:35 COMPACT LAYOUT REDESIGN: The former "Main output / LIVE OUTPUT - LP Ghana" pane is now the single big PREVIEW; the old separate Preview pane was removed. Removed the visible "Full Bible verse (staged - not Live)" group - spoken verses now show their full text inline in a larger "Spoken Scripture detected" list. Bible browser/search is a narrow portrait column on the left; Live display and Preview are two big landscape panes across the top; Queue sits directly under the Live transcript listener. Window size reduced to 1380x820 (minimum 1120x700). All internal/preview aliases and hidden compatibility widgets retained. 22/22 tests pass.

23:15 RUNTIME FIXES FROM LIVE LOG: (1) QPushButton.clicked passes a bool to connected lambdas, so row buttons such as Preview/Live/Present were receiving False instead of the captured verse entry - changed all captured-entry lambdas to `lambda *_a, e=entry: ...`. (2) OpenLP's Bibles plugin search returns `[reference, text]` rows; the fallback was POSTing a numeric id to /plugins/bibles/add, which OpenLP fed into parse_ref() and returned HTTP 500. `_search_item_id()` now extracts the reference string for Bibles while keeping dict ids for other plugins. Added regression tests; 22/22 pass.

SHORTCUT / DEPLOYMENT NOTE 23:25: The Desktop shortcut
  C://Users//DELL//Desktop//LP Ghana AI Studio.lnk
launches pythonw.exe from C://Users//DELL//Desktop//LP Ghana AI, NOT from the
workspace folder. Source edits made in the workspace do not reach that copy
until the changed .py files are copied into the Desktop\LP Ghana AI folder.
On 2026-11-19 23:25 lp_ghana_studio.py, lp_dispatcher.py, studio_launcher.py,
README.txt and scripts/test_continuous_stream.py were synced there (old copies
kept in backup_before_layout_sync_20261119\), stale .pyc files removed, and the
deployed copy passed 22/22 tests.

AKAN / TWI FIX 23:40: Two causes were found. (1) OpenLP has a 5-verse
stub called 'akan bible' marked dual_language_akan and the full 31,104-verse
'TWERE KRONKRON'. The old auto-selection took the first marked Bible, so Akan
projections resolved no verses. projector.py now ranks candidates by verse
count: real data selects HOLY BIBLE (English) + TWERE KRONKRON (Twi).
(2) Spoken-verse matching only tried Akan data when dialect was exactly 'ak'
or 'akuapem', so the Studio default 'asante_twi' skipped Twi entirely.
lp_ghana_unified.py now tries ('ak','en') for all Twi/Akan dialect names.
24/24 tests pass in both workspace and Desktop deployment.

AKAN WHISPER INTEGRATION 03:35: Added akan_whisper.py, a lazy adapter for the
user-installed GiftMark/akan-whisper-model (967 MB cached, transformers format -
faster-whisper cannot load it). The primary faster-whisper recogniser still runs
first; only chunks detected as non-English (or showing Twi orthography ɛ/ɔ/ŋ)
are re-transcribed by the Akan model, and only when its output passes an Akan
orthography gate is it accepted. Transcript now carries .language; the unified
streamer uses language='ak' to force Twerɛ Kronkron text + payload so projection
switches to the Akan Holy Bible automatically. Default ON; disable with
LP_GHANA_NO_AKAN_WHISPER=1. transformers installed in both venvs (Desktop venv
pip was broken - used workspace pip --target). 30/30 tests pass in both copies.

OFFLINE AKAN BIBLE BRIDGE 04:10: Added akan_bible_bridge.py - fully offline
voice-to-verse module: swappable ASRBackend with FasterWhisperASR.transcribe_array()
using local CT2 model C://Users//DELL//Desktop//LP Ghana AI\models\akan-whisper-ct2
(local_files_only=True, device='cpu', compute_type='int8', lazy load);
MicrophoneCapture (sounddevice 16kHz mono float32, background threading.Thread,
start()/stop()); BibleStore/BibleCorpus load OSIS (inline + nested), Zefania and
raw XML, normalised to Book.Chapter.Verse so 31,104 Twi verses align with 31,102
KJV verses (31,077 aligned refs); is_akan_speech gate (ɛ/ɔ/ŋ + marker words);
rapidfuzz fuzz.WRatio scoring with token prefilter, EXACT >=88, CLOSEST >=55.
match_transcript returns dict with status/verse_id/twi_text/english_text/score/
transcript and always returns best candidate as 'closest' above threshold.
AkanBibleBridge exposes on_transcript/on_match callbacks and process_array().
Studio integration: lp_ghana_studio.py has 'Start English listener' and
'Start Akan listener' toggles in the Live transcript pane. The two are mutually
exclusive: starting one stops the other so only one owns the mic/GPU. Bridge
callbacks emit Qt signals bridgeTranscript/bridgeMatch so GUI work runs on the
main thread; match -> parse_verse_id -> _present_match/_stage_and_push with
language='ak'. Model/XML loading runs in a QThread worker.
Self-test: python akan_bible_bridge.py. Regression suite:
venv\Scripts\python.exe scripts\test_continuous_stream.py (46/46 pass in both
workspace and Desktop deployment, including listener-label, mutual-exclusion
and anti-hallucination tests).

ASR HALLUCINATION FIX (2026-11-20 19:00): both Whisper paths invented words,
especially during silence. Reproduced on 4 s of pure silence with the old
settings: 'ʻɛm, ʻɛm, ʻɛm, ...'. Root causes: a long Bible-book initial_prompt
injected into every rolling 4 s window, greedy decoding (beam=1/best_of=1/
temperature=0), VAD off on the Akan re-check, and no confidence filtering.
New shared module asr_decode.py supplies the same safe profile to the English
listener, AkanWhisper and the offline Akan bridge: no initial_prompt (optional
short hint via hotwords only), beam=5/best_of=5, temperature fallback list,
log_prob/no_speech/compression thresholds, VAD, word timestamps,
hallucination_silence_threshold, repetition penalty/n-gram ban, plus a second
clean_transcript() pass that drops low-confidence and repetitive segments.
Verified on the GPU: silence and a 120 Hz hum now transcribe as empty text for
both models instead of invented scripture. Tuning env vars (all optional):
LP_GHANA_ASR_BEAM, LP_GHANA_ASR_BEST_OF, LP_GHANA_ASR_MIN_LOGPROB,
LP_GHANA_ASR_NO_SPEECH, LP_GHANA_ASR_MAX_COMPRESSION,
LP_GHANA_ASR_HALLUCINATION_GAP, LP_GHANA_ASR_REPETITION_PENALTY,
LP_GHANA_ASR_NO_REPEAT_NGRAM, LP_GHANA_ASR_HOTWORDS. The English model now
loads with local_files_only=True (set LP_GHANA_ASR_ALLOW_DOWNLOAD=1 to allow a
download) so an HF hub/proxy 502 cannot block startup. Set LP_GHANA_ASR_PROMPT=1
to re-enable the old Ghanaian terms as a SOFT hotword hint (never as prompt).
True weight-level fine-tuning was NOT done: there is no labelled Akan/English
speech dataset here (data/akan_bibles/raw/*.parquet is text-only, not audio).

ENGLISH LISTENER LANGUAGE LOCK (2026-11-20 19:26): the English listener used
auto language detection and an attached Akan adapter, so non-English chunks
were REPLACED with Twi text (and tagged 'ak', which also selected the Twi Bible
for projection). The unified backend now creates WhisperSTT with
language='en', english_only=True and akan_whisper=False: the decoder is forced
to English, the Akan adapter is never loaded on that path, any chunk containing
Twi orthography (ɛ/Ɛ/ɔ/Ɔ/ŋ/Ŋ) is dropped rather than emitted, and every
transcript is tagged 'en'. The dedicated Akan listener remains the only path
that produces Twi. Verified: 48/48 tests pass in both copies.

AKAN PROJECTS TWI ONLY (2026-11-20 19:46): the Akan bridge previously joined
twi_text + english_text into one passage, and the unified streamer fell back
to KJV text or joined English+Akan whenever dual was set. Fixed across all
Akan paths: the bridge sends twi_text only with dual=False; Akan matches in
LivePassageStreamer._resolve_text use the Twi Bible with no English fallback
and ignore dual; LiveProjector.project forces dual=False and language='ak';
Studio _stage/_present_match/_record_detection resolve Akan matches from the
Twi Bible first with no English fallback; ASR-tagged Akan spoken quotes are
searched in the Twi Bible only. English behaviour is unchanged. 52/52 tests
pass in both copies (4 new AkanOnlyProjectionTests).

AKAN PHRASE MATCHING (2026-11-20 20:19): the Akan listener also recognises
Bible phrases spoken with no reference ("Mfitiaseɛ no Onyankopɔn bɔɔ ɔsoro"
-> Genesis 1:1) via the offline bridge's Twi-corpus fuzzy matcher. Akan
matches now go to the 'Spoken Scripture detected' pane with the full Twi verse
and the spoken phrase, staged only - they are NOT auto-projected. The operator
uses Preview / Live on that row. Repeated rolling chunks are deduplicated for
5 seconds. Twi text only: the aligned KJV text stays metadata. 53/53 tests
pass in both copies.

DARK & GOLD UI REDESIGN (2026-11-24): removed the lime-green outlines/fills
across the whole app. Palette: #121417 page, #1A1D23 cards, #2A2F3A hairline
borders, #F3F4F6 text, #9CA3AF secondary, warm gold #D4AF37/#E5C158 reserved
for the active tab, primary "Push live"/"Push to live" actions and key
highlights. The only emerald (#10B981) is the single top-right live-output dot.
Tabs are minimal gold-underline tabs; utility controls are compact dark
buttons; the Scriptures page is now three columns - left Bible browser,
center Live display + Live transcript + Queue, right Preview + Recent
detections + Spoken Scripture - with larger padding, zebra/hover list rows,
a gold left indicator on selected verses, consistent button heights and a
subtle bottom status bar. apply_theme() in lp_ghana_ai_app.py uses the same
palette. No widget, signal, XML, queue or ASR binding was changed. 58/58
tests pass in both copies (5 new StudioThemeTests).

WORKSPACE VIEW REFINEMENT (2026-11-24 00:41): added a Views dropdown beside
Settings with checkable Live transcript (on), Queue (off) and Recent
detections (off) items; the latter also hides the Spoken Scripture card.
Preferences persist in studio_view_prefs.json and are restored on startup.
Panels are only hidden, never destroyed, so listeners/queues keep state;
Live display and Preview take the freed stretch space. The Preview canvas no
longer contains PREVIEW/STAGED labels - they are 11px muted/gold pill badges
on the right of a dedicated Preview title row, leaving the full pane for the
auto-fitted large bold verse above Previous/Next/Push live. While a listener
runs, HEARD (explicit digits only), PARSED, UNQUOTED and Akan bridge matches
mirror their candidate reference into the Scripture browser search, Book,
Chapter and verse highlight - without staging anything. Clicking or typing
in the search bar sets a manual override that listener updates cannot cross;
a new listening session clears it. 64/64 tests pass in both copies (6 new
StudioWorkflowTests).

MINIMAL BEZELS + SPOKEN UNDER PREVIEW (2026-11-24 00:54): group boxes no
longer draw outer bezels - surfaces are distinguished only by #121417 base vs
#181B20 cards, with 2px-4px gaps and 1px subtle input/button hairlines.
Workspace margins, group padding and list/button padding were tightened; the
Preview header badges and the large auto-fitted verse are unchanged. The
right column is now Preview -> Spoken Scripture detected -> Recent detections.
Spoken Scripture is always visible (its nested frame and duplicate hint label
were removed) and keeps Stage in Preview / Push to live / Clear list wiring;
the Views "Recent detections" checkbox now toggles ONLY the Recent detections
history card. Queue toggling expands Live display, Recent detections toggling
expands Preview; listeners, timers, queue state and live search sync are
untouched. 65/65 tests pass in both copies.

LIVE EMPHASIS + NEWEST-FIRST SPOKEN SCRIPTURE (2026-11-24 22:56): a shared
RepetitionTracker watches a rolling 14 s transcript window from BOTH listeners.
A 2-4 word phrase repeated twice, or a 4+ character word (stop words excluded),
is painted as a gold-on-dark-gold accent pill inside the displayed verse only
- if the term is not in that verse, nothing changes. Repeat emphasis is reset
whenever a different verse is staged, on Next/Previous, and via the new
"Clear highlight" button in the Preview title row. Recent detections and
Spoken Scripture rows now insert at index 0 (newest first) and suppress an
immediate back-to-back duplicate of the same reference. Spoken Scripture rows
show the reference only; the full passage stays on the entry so "Stage in
Preview" / row "Live" still project the complete verse. Added 6
EmphasisAndOrderingTests (suite total 71). NOTE: the shell sandbox was down for
this edit session, so the suite could NOT be executed here - run
venv\Scripts\python.exe scripts\test_continuous_stream.py to verify before
relying on the 71-test claim.

LIVE LOCK + ONE-STEP RESTORE (2026-11-25 07:35): execution environment
recovered; the 71-test suite ran and exposed one real newest-first bug -
QListWidgetItem(parent) appended first and insertItem(0, item) left the custom
row widget behind on the old row. Items are now created unparented so the row
label moves to index 0. Added compact "Lock Live" / "Restore Last" controls in
the Live display header. Lock Live turns warm gold (#D4AF37) when checked and
routes EVERY LIVE entry point through one gate: manual Push live / Push to
live / Present, listener auto-projection, and Next/Previous slide progress.
Preview browsing and staging continue normally while Live is frozen; late
LIVE events cannot repaint the Live pane. The immediately preceding Live verse
is kept in memory; Restore Last is enabled only while unlocked and re-pushes
that verse to LP Ghana in one click (clicking again swaps back). 8 new
LiveLockAndRestoreTests were added; 79/79 tests pass in BOTH workspace and
Desktop copies. Old Desktop files were backed up in
backup_before_live_lock_20261125_0735\.

VOICE VERSE NAVIGATION (2026-11-25 07:45): HEARD and Akan transcript lines now
feed a strict verse-command parser. Only explicit phrases trigger movement:
"next verse" / "go to the next verse" / "read the next verse", "previous verse"
/ "go back to the previous verse" / "bring back the previous verse" /
"go back one verse", and direct cues such as "verse 3", "verse ten",
"go to verse 20", "read verse 14" and Twi "nkyekyem du". Loose "go forward" or
"go back" alone never move anything. Number words reuse scripture_parser's
English/Twi number table. The target is resolved ONLY inside the active book
and chapter (Preview first, then frozen Live, then browser); out-of-range
verses are ignored with a status message and never blank the screen. With Lock
Live OFF the verse updates Live, Preview and browser selection and is pushed
to LP Ghana; with Lock Live ON it is staged into Preview only. Theme, layout,
listeners, emphasis, Views toggles and all projection buttons are unchanged.
Added 7 VoiceVerseNavigationTests; 86/86 tests pass in BOTH workspace and
Desktop copies. Old Desktop files were backed up in
backup_before_voice_nav_20261125_0745\.

GHANAIAN ENGLISH LISTENING PROFILE (2026-11-25 07:58): the English listener
now defaults to a Ghanaian English accent profile. Whisper has no separate
Ghanaian language code, so this is a SHORT soft hotword bias (chapter, verse,
next/previous verse, go to/read verse, common book names), not a weight
retrain. It is applied only to the English path; the Akan listener/projection
stay unchanged, language='en' + english_only=True remain forced, and
initial_prompt stays disabled. Overrides: LP_GHANA_ENGLISH_ACCENT=neutral (or
us/uk) restores the accent-agnostic decoder, LP_GHANA_ENGLISH_HOTWORDS replaces
the bias list, LP_GHANA_ASR_HOTWORDS still overrides globally, and the
standalone CLI accepts --accent ghanaian|neutral. Verified on the local cached
small model on CUDA: 4 s of silence and a 120 Hz hum both decode to empty text
with the Ghanaian profile, so the old scripture hallucinations do not return.
Added 2 ASR tests; 88/88 pass in BOTH workspace and Desktop copies. Old
Desktop files were backed up in backup_before_ghanaian_profile_20261125_0758\.

BILINGUAL TRANSLATION SWITCHING (2026-11-25 08:30): added strict voice cues and
a compact EN / TWI segmented pill in the Live display header. Twi/Akan cues
include "in Twi", "the Twi says", "read in Twi", "in Akan", "Akan version" plus
speech-to-text spellings "Twee"/"Tree" inside the same cue phrases; English
cues are "in English", "the English says", "read in English", "English
version". Bare "tree"/"Twi"/"English" never switch anything. Both HEARD and
Akan transcript lines feed the cue parser. Switching looks up the EXACT same
book/chapter/verse in the loaded KJV or Twerɛ Kronkron data. With Lock Live OFF
both Live and Preview update and the verse is re-pushed; with Lock Live ON only
Preview changes. A missing XML/verse gives a brief status message and leaves
the current display untouched. Browser translation/selection follows silently;
theme, layout, listeners, emphasis, Views and navigation controls are unchanged.
Added 7 BilingualTranslationSwitchTests; 95/95 tests pass in BOTH workspace
and Desktop copies. Old Desktop files were backed up in
backup_before_bilingual_switch_20261125_0830\.

OPERATOR-ONLY DARK / LIGHT MODE (2026-11-26 11:45): the Theme menu now has
checkable "Operator Mode: Dark" and "Operator Mode: Light" entries. Dark is the
default and is byte-for-byte the existing #121417 / #181B20 / #F3F4F6 /
#D4AF37 charcoal-and-gold look. Daylight uses #F4F5F7 page surfaces, #FFFFFF
cards, #1A1D21 text, #D8DCE3 hairlines and warm #B8860B / #D4AF37 gold accents;
on-page verse references use the darker #B8860B in Daylight so they stay
legible on off-white. The selection is saved as "operator_mode" in the existing
studio_view_prefs.json and is merged with the Views toggles, so neither setting
erases the other. CRITICAL ISOLATION CHANGE: startup no longer calls
QApplication.setStyleSheet(). The operator stylesheet is installed only on the
root (ID-selector only), top bar, Scriptures page and Songs page; the Slides
page receives host/background rules only, so the embedded OpenLP widget tree -
and therefore the second-screen / audience projection - keeps its own styling.
A fake embedded projection widget keeps its own QSS across theme switches.
Rich scripture HTML, emphasis highlights, Lock Live, Restore Last, Views,
listeners, voice navigation and the EN/TWI pill all follow the operator palette
or remain unchanged as appropriate. Added 7 OperatorModeIsolationTests;
102/102 tests pass in BOTH workspace and Desktop copies. Old Desktop files were
backed up in backup_before_operator_light_mode_20261126_1145\.

AUDIENCE / SECOND-SCREEN PROJECTION THEMES (2026-11-26 13:10): the Theme menu
now includes "Audience / Second Screen Themes...", opening a dialog with five
offline swatch cards and a small local preview thumbnail. Presets: Classic
Sanctuary Dark, Open Bible Parchment, Cathedral Royal Blue, Warm Worship Amber
and Pure High-Contrast Black (#000000). Backgrounds are generated locally with
Qt + NumPy gradients, glow and fine texture - no internet and no downloaded
images. "Choose Custom Image..." accepts local .jpg/.jpeg/.png/.webp church or
Bible photos; "Clear Custom Image" returns to the preset. An automatic
readability scrim darkens photos/dark themes and softens parchment contrast;
it can be switched off. The selection, image path and scrim flag persist as
audience_theme / audience_image / audience_scrim in studio_view_prefs.json.
A moved or deleted custom image safely falls back to Classic Sanctuary Dark.
Generated OpenLP v2 image themes are installed into LP Ghana's own themes
folder and activated through Remote API /controller/theme; the app also
re-applies the saved theme at startup, including external LP Ghana on port
4316. Repetition emphasis is now also projected: repeated phrases are wrapped
in OpenLP's protected colour + bold tags with contrast chosen per audience
theme (yellow/white on dark themes, red on parchment), and changes are
debounced and re-pushed to the live verse. Operator cockpit styling is
unchanged: no audience image is ever placed behind a cockpit pane, Operator
Dark/Light isolation remains widget-scoped, and Lock Live still controls every
live push. Added 10 AudienceProjectionThemeTests; 112/112 tests pass in BOTH
workspace and Desktop copies. Old Desktop files were backed up in
backup_before_audience_themes_20261126_1310\.

DIRECT MULTI-MONITOR PROJECTION (2026-11-26 13:41): the Outputs menu now has
"Send Live to..." and "Send Preview to..." submenus listing every connected
monitor with a checkmark on the current assignment. Right-clicking the Live
display pane, the Preview pane, or the Outputs button opens the same dynamic
screen list with "Close / Hide ... Screen". Two independent borderless
full-screen windows are created: Audience Live mirrors the current Live verse,
repetition emphasis and the selected offline Audience Theme (including its
readability scrim), while Stage Preview mirrors the staged Preview verse and
reference on a fixed clean dark stage surface. Pressing Esc inside either
window hides only that projection window; the operator Studio stays open.
The top-right badge now shows active local assignments such as "LIVE: Display
2" and "PREVIEW: Display 1". When a local Live screen is active, Remote API
failures no longer show the blocking "LIVE FAILED" / localhost:4316 error;
the status instead says the remote is offline while the local display remains
live. Assignments persist as direct_live_screen / direct_preview_screen in
studio_view_prefs.json and are restored on launch only when those monitor
indices still exist. Operator Dark/Light mode, OpenLP Remote API projection,
Lock Live, Restore Last, emphasis, voice cues and all listeners are unchanged.
Added 9 DirectMonitorOutputTests; 121/121 tests pass in BOTH workspace and
Desktop copies. Old Desktop files were backed up in
backup_before_direct_outputs_20261126_1341\.

STABILITY / THREAD-AFFINITY FIXES (2026-11-26 14:12): studio_fatal.log showed
Windows access violations while a StudioActionWorker ran
LPGhanaDispatcher.set_theme(). Root causes found and fixed: (1) the dispatcher
console callback wrote straight into the operator QPlainTextEdit from background
threads via prepare()/check_connection(); it now emits a queued Studio signal.
(2) set_theme() unnecessarily ran a full connection/plugin probe on every
switch; that probe is removed, while 401 re-login still works inside _request.
(3) one requests.Session was shared by theme, listener and GUI probe threads;
loopback sessions are now thread-local and connection/auth state is guarded by
a re-entrant lock. (4) OpenLP's /controller/themes/reload and /controller/theme
routes touched Qt-owned theme widgets from Flask worker threads; they now use a
main-thread QObject bridge with queued Qt slots. (5) Akan audio callbacks held
a strong Studio reference and could emit through a deleted signal source after
a listener restart; they now hold a weak reference and ignore stale owners.
(6) faster-whisper and Akan CT2 decode calls are serialised with locks so a
stale worker cannot overlap native GPU calls during a listener swap.
A new studio_diagnostics.py installs sys.excepthook, threading.excepthook and
faulthandler (all threads) into crash_debug.log at the earliest startup point;
older studio_crash.log / studio_fatal.log hooks are chained, not replaced.
Added 6 StabilityAndCrashDiagnosticTests; 127/127 tests pass in BOTH workspace
and Desktop copies. Desktop files were backed up in
backup_before_stability_fixes_20261126_1412\.

AUDIENCE IMAGE POOL / MANUAL ROTATION / SMART PLACEMENT (2026-11-26 15:17):
the Theme dialog now offers "Add Images..." with multi-file selection
(.jpg/.jpeg/.png/.webp), a persistent Audience Image Pool list, Remove
Selected and Clear Pool. Each imported image is decoded and downscaled ONCE to
at most 1920x1080; a scaled PNG plus a JSON placement sidecar is written under
data/audience_themes/pool. Zone analysis uses a 320x180 thumbnail and measures
brightness + edge/detail variance in Top, Center and Bottom zones. The result
is stored on the pool entry and in the sidecar, so reopening the dialog,
restarting Studio or changing verses never repeats analysis. A bounded LRU holds
at most 4 QPixmaps and old generated files are pruned, keeping RAM/VRAM flat.
Top bar controls "◀ BG", "BG n/N" and "BG ▶" step through the pool one image at
a time; there is no timer and no verse-triggered rotation. The same controls are
available inside the Theme dialog. Placement override offers Auto (Smart
Space), Top, Bottom and Center. Auto resolves to each image's stored calm zone;
the chosen zone drives the local readability scrim, OpenLP v2
display.vertical_align / font geometry, and the direct Live window's text
alignment. Selecting a preset keeps the pool but deactivates it; Clear Pool
returns fully to the built-in preset. Moved or deleted files are skipped safely
and never blank the projection. Pool entries, active index, active flag and
placement persist as audience_image_pool / audience_image_index /
audience_pool_active / audience_placement in studio_view_prefs.json, merged
with Views, Operator Mode, Audience Theme and direct-screen preferences.
Operator Dark/Light isolation, Lock Live, Restore Last, emphasis, voice cues,
direct monitor outputs and all stability fixes remain intact. Added 8
AudienceImagePoolTests; 135/135 tests pass in BOTH workspace and Desktop copies.
Desktop files were backed up in backup_before_image_pool_20261126_1517\.

OPERATOR PREVIEW / LIVE AUDIENCE-THEME MIRROR (2026-11-26 16:14): the
operator Preview box and Live display box now use a dedicated
AudienceStageBrowser. Both panes paint the active audience preset, custom image
or active pool image, the generated readability scrim and the same open-space
text placement (Auto/Top/Bottom/Center) used by the second-screen OpenLP and
direct projection windows. A slightly stronger compact-scrim tint is painted
over the cached background so small operator text stays legible; scripture,
reference and repetition emphasis use audience contrast colours instead of the
operator palette. The surrounding cards, headers, buttons, scripture browser,
Views, Lock Live / Restore Last, EN/TWI pill and all other studio chrome still
follow Operator Dark/Light mode. Switching Operator Mode re-applies the audience
surface explicitly, so Light Mode can never wipe the previewed background.
Decoded backgrounds live in a bounded 4-pixmap cache and each stage scales only
when its size/theme changes; paint events reuse that result and never decode or
reload files. Existing Preview staging, Live freeze, right-click screen
assignment, manual BG rotation, voice cues and emphasis refresh behaviour are
unchanged. Added 6 OperatorStageThemeMirrorTests and updated the existing
emphasis assertion to audience contrast; 141/141 tests pass in BOTH workspace
and Desktop copies. Desktop files were backed up in
backup_before_stage_mirror_20261126_1614\.

CONTEXTUAL CHAPTER MODE VOICE NAVIGATION (2026-11-26 17:06): once any book is
active in Preview, Live or the Scripture browser, standalone chapter cues now
navigate inside that book. English forms ("chapter 6", "chapter six", "go to
chapter 3", "chapter 6 verse 2", "chapter six verse two", "chapter 6:2") and
Akan/Twi forms ("ti 6", "ti asia", "ti 6 nkyekyemu 2", "ti asia kyekyemu
mmienu") are accepted. Chapter only resolves to Chapter X, Verse 1 and updates
the active chapter, so a following "verse five" resolves within the new
chapter. Digits and spoken number words use the existing English/Twi numeral
table. A named book in the utterance is left to the normal full-reference
parser; with no active book the chapter cue is ignored rather than guessed.
Chapter and verse existence are validated against the loaded XML Bible before
anything changes: out-of-range chapters/verses leave the current display
untouched with a brief status message. A three-second phrase-level cooldown
deduplicates overlapping streaming chunks. Every resolved reference is logged
at the top of the Spoken Scripture detected panel, staged into Preview and
drives the browser search; Live display and OpenLP projection update only when
Lock Live is off. When locked, Preview and Spoken detections still update and
Live stays frozen. All chapter work runs through the existing GUI-thread slot
handlers, so thread-safe signal behaviour is unchanged. Added 7
ContextualChapterModeTests; 148/148 tests pass in BOTH workspace and Desktop
copies. Desktop files were backed up in backup_before_chapter_mode_20261126_1706\.

BUILT-IN NDI OUTPUT / LOWER THIRD / RESOLUTION / STAGE CONTROLS (2026-11-26
17:35): a new ndi_output.py provides NDIOutputManager, advertising the stream
as LP-Ghana-Live. cyndilib is imported safely: if it is not installed the app
keeps working and the Outputs menu shows "NDI unavailable - run: pip install
cyndilib" instead of failing at startup. The sender uses RGBA VideoSendFrame
with real alpha and write_video_async(memoryview(...)). Frames are rendered
offscreen on the GUI thread only when Live scripture, emphasis, theme, layout,
Clear Text, Text Size or resolution changes; a 500 ms keep-alive re-sends only
the cached byte frame (2 fps) so Wi-Fi and GPU stay quiet. The sender is closed
on disable, resize and application exit, and the top badge shows "NDI: ON".
Outputs now includes Enable NDI Output (LP-Ghana-Live), Layout Mode (Full
Screen / Lower Third), Lower-Third Theme, Output Resolution presets, and a
custom Width x Height dialog. Lower Third uses built-in themes only, including
Transparent (NDI Alpha), and never renders an imported/custom pool image; the
transparent frame leaves all pixels outside scripture at alpha 0 for OBS/vMix
keying. Switching back to Full Screen restores the saved custom/pool image,
index and placement automatically. Live display header adds Clear Text and a
compact Text: Auto / - / + control; these affect only the Audience Live window
and NDI frame, never the operator studio. NDI enabled, layout mode,
lower-third theme, output resolution and text size persist in
studio_view_prefs.json. Operator Dark/Light isolation, Lock Live, Restore Last,
image pool, right-click screen assignment, emphasis and all voice navigation
are unchanged. Added 11 NDIAndStageOutputTests (mocked cyndilib); 159/159 tests
pass in BOTH workspace and Desktop copies. Desktop files were backed up in
backup_before_ndi_20261126_1739\.

PREVIEW LOCKED TO FULL SCREEN / LIVE DISPLAY FOLLOWS OUTPUT MODE (2026-11-26
18:22): operator Preview is now permanently bound to the saved Full Screen
audience theme, including custom/pool images, smart open-space placement and
readability scrim. It never enters Lower Third, so the operator always inspects
the full verse and its real Full Screen background before pushing live. The
operator Live display alone follows the Output Mode toggle together with the
Audience Live window and NDI stream: Lower Third switches it to a proportional
bottom banner using built-in themes only (no imported images), and Full Screen
restores the custom/pool image. The Outputs menu now labels the selector
"Output Mode". All scene changes stay on the GUI thread; Clear Text and Font
Size still affect only audience outputs while Studio keeps the verse loaded.
Added one more NDIAndStageOutputTests case; 160/160 tests pass in BOTH workspace
and Desktop copies. Desktop files were backed up in
backup_before_preview_lock_20261126_1818\.

LOWER THIRD BAND CONTAINMENT (2026-11-26 18:34): a shared
``lower_band_geometry()`` now defines one broadcast-safe bottom band (~28% of
frame height) plus an inset text rect with left/right/top/bottom margins. The
operator Live display clips its text viewport to that exact rect via
``setViewportMargins()`` and re-fits the reference + full verse to the band on
every resize/theme/verse change; Preview stays Full Screen and is untouched.
The Audience Live window applies the same rect through its layout margins, so
on-screen text cannot drift into the middle or top of the frame. The NDI frame
generator uses the same band and text rect, caps manual Text Size to the fitted
size instead of allowing overflow, and clamps the draw origin so text never
starts above the band or clips at the frame edge. Lower Third auto-fit may
descend to 5pt inside the compact band so long verses still fit; emphasis
highlights and the reference header are included in the fit measurement. Added
3 offline regression tests; 163/163 tests pass in BOTH workspace and Desktop
copies. Desktop files were backed up in
backup_before_lower_band_containment_20261126_1834\.

LOWER THIRD ALWAYS-TRANSPARENT UPPER CANVAS (2026-11-26 18:50): Lower Third now
clears the complete render surface to alpha 0 before painting anything. The
operator Live display uses WA_TranslucentBackground and a new
``_paint_lower_surface()`` that paints only the bottom band, so the surrounding
studio surface shows through above it with no copied or shifted graphic and no
opaque black/coloured backdrop. The Audience Live window and NDI RGBA frame use
the same rule: full-frame alpha 0, then only the band may be painted. A QPainter
clip rectangle is applied to the band so a wide source image scaled with
KeepAspectRatioByExpanding can no longer spill upward; this was the duplicate
upper graphic band. Built-in and Transparent lower themes behave identically
above the band. Full scripture fitting, safe margins, emphasis highlights,
Clear Text, Text Size cap, Preview Full Screen lock, Output Mode sync and all
voice/safety features are unchanged. Added 1 offline regression test covering
NDI, Audience window and operator Live surface alpha; 164/164 tests pass in
BOTH workspace and Desktop copies. Desktop files were backed up in
backup_before_transparent_upper_canvas_20261126_1850\.

SCRIPTURE TYPOGRAPHY: FONT FAMILY / STYLE / SIZE (2026-11-26 19:17): Theme menu
now contains Typography with Font Family (system fonts plus a clean Segoe UI
default and Unicode fallbacks), Font Style (Regular, Bold, Italic, Bold Italic)
and Font Size (Auto, -, +, Custom Size...). The existing Live-bar Text control
remains and is synchronised with the menu. Font family/style/size are sanitised
and persisted as scripture_font_family / scripture_font_style /
output_text_size in studio_view_prefs.json. All chosen values are pushed from a
single GUI-thread `_apply_typography()` path into the operator Live display,
operator Preview, Audience Live window, Stage Preview window and the NDI RGBA
frame builder. They never touch Operator Dark/Light chrome. Repetition emphasis
uses its own strong weight and remains visible in every style; the reference
header stays 700 weight for legibility. Manual sizes are capped by the fitted
size in both Full Screen and Lower Third, so the lower band keeps its safe
margins and transparent upper canvas. Added 5 ScriptureTypographyTests;
169/169 tests pass in BOTH workspace and Desktop copies. Desktop files were
backed up in backup_before_typography_20261126_1917\.

TOP-BAR MENUS: OUTPUTS / THEME / STUDIO / REMOTE / SETTINGS / VIEWS (2026-11-26
20:14): the six top-bar menus are now clearly separated by purpose.
- Remote shows the live status readout (offline default
  ``API offline - auth=false, bibles=false``), ``Refresh / Check Status``, the
  note ``Detected/presented verses are sent to LP Ghana Live`` and a checkable
  ``Send detected/presented verses to LP Ghana Live`` toggle. Turning that
  toggle off pauses LP Ghana Live pushes while Preview staging, Spoken
  Scripture detection and the operator UI keep working. ``_check_api()``
  refreshes the readout and the open Remote menu on the GUI thread.
- Settings keeps the ASR endpoint readout
  ``http://localhost:4316/api/v2/asr?model=small&punc=int8`` and the verse-push
  note, with ``Operator Mode`` (Dark / Light) and ``Reset / Save Settings``
  (Save Settings, Reset Settings...) grouped in submenus plus ``Settings
  Details...``. Operator Dark/Light still restyles only the operator chrome.
- Studio is populated instead of empty: Scripture Workspace and Embedded LP
  Ghana views, checkable English / Akan Listener controls wired to the real
  listener buttons, and disabled status rows for Preview Locked to Full
  Screen, Live Display Synced with Output Mode, current Output Mode, Lock Live
  and Restore Last availability.
- Outputs stays output-only: Output Mode (Full Screen / Lower Third), Output
  Resolution (presets and custom Width x Height), Enable NDI Output
  (LP-Ghana-Live), Lower-Third Theme, Clear Text, Lock Live, Restore Last and
  the Send Live to... / Send Preview to... screen menus.
- Theme stays appearance-only: Built-In Themes, Font Family, Font Style, Font
  Size and Repetition Emphasis. The former Typography submenu was flattened so
  Font Family / Style / Size are directly visible; the Live-bar Text control
  remains synchronised. Repetition Emphasis now has an Enabled toggle and
  Clear Current Highlights; disabling it suppresses emphasis projection while
  leaving verse navigation and other highlights state intact.
- Views remains the panel visibility toggles only.
Studio, Remote and Settings rebuild on ``aboutToShow`` so status is fresh.
``_save_all_settings()`` writes Views, Operator Mode, Audience, Output Mode,
Resolution, NDI and Typography (the Live push toggle is session-only).
``_reset_settings()`` restores defaults without clearing the audience image
pool. Added 5 TopBarMenuTests; 174/174 tests pass in BOTH workspace and
Desktop copies. SHA256 parity confirmed. Desktop files were backed up in
backup_before_topbar_menus_20261126_2020\.

SLIDES TAB: LOCAL DECKS, TEMPLATES, LOOP AND SHARED OUTPUT (2026-11-26 21:36):
the Slides top tab is now a two-tab workspace. "Slide Decks" contains three
columns: Decks/Sets (New, Rename, Copy, Delete and a Loop Slides checkbox),
Slides in Deck (Add, Delete, Up, Down, Previous, Next) and a Slide Editor
(Title/Heading, Body Text, Footer/Note, four starter templates, Split into
Slides, Stage in Preview and Push Live). "LP Ghana / OpenLP" keeps the embedded
manager on its own tab; Studio/Remote/Settings "Show/Open Embedded LP Ghana"
actions now open that tab directly. Deck data lives in the new Qt-free
``slides_data.py`` module and is persisted atomically in ``slides_decks.json``
with bounded deck/slide counts and safe fallback on a corrupt file. The split
helper honours blank lines and ``---``/``===`` separators, and numbers titles
``(1/N)`` when one slide becomes several. Loop Slides only wraps Previous/Next
at the deck edges; it has no timer and never alters a staged or live slide by
itself.

Slide staging and Live pushing reuse the existing freeze-aware pipeline:
Preview stays permanently Full Screen while Live display, the Audience Live
window and the ``LP-Ghana-Live`` NDI RGBA frame follow Output Mode, Output
Resolution, Clear Text, Font Family/Style/Size, Lock Live and Restore Last.
Lower Third slides use built-in/transparent themes only, with alpha 0 above the
bottom band and the full slide fitted inside it. Slides are tagged
``is_slide`` so they never become fake scripture verses in the LP Ghana Remote
controller, emphasis worker or voice navigation; Restore Last swaps back
locally. Operator Dark/Light styles the slide editor but never the embedded
OpenLP tree or projection surfaces. Added 7 SlideDeckTests; 181/181 tests pass
in BOTH workspace and Desktop copies. Desktop files were backed up in
backup_before_slides_20261126_2138\.

SONGS TAB: CHURCH SONG LIBRARY AND LYRIC PROJECTION (2026-11-26 21:55): the
Songs tab is now a real workspace. A top search/filter bar filters live by
title, lyric text or category/language (English, Akan/Twi, Hymns, Worship, ...)
and provides + New Song, Edit, Delete, Import Songs... and Import Folder...
buttons. The library list loads the selected song's structured stanza cards
(Verse 1, Chorus, Verse 2, Bridge, ...); each card has Stage and Live buttons,
and Previous / Next steps through stanzas. The Song Editor creates or edits
Title, Category/Language and Lyrics, automatically splitting stanzas on blank
lines or ``[Verse 1]`` / ``[Chorus]`` / ``[Bridge]`` tags and showing the
detected stanza count while typing.

The new Qt-free ``songs_data.py`` persists songs atomically in
``songs/songs.json`` with bounded sizes, safe corrupt-file fallback and
duplicate-safe imports. Bulk import supports a multi-sheet ``.xlsx`` workbook
(one song per worksheet; sheet name or first header line becomes the title;
blank rows and section labels split stanzas) and folder or multi-selection
``.txt`` lyric sheets (filename = title, blank lines = stanzas). ``openpyxl``
is installed in both app venvs and listed in requirements.txt, but the
importer degrades safely with a clear status message if it is missing.

Stanzas use the same freeze-aware pipeline as slides: Preview stays Full
Screen, while Live display, Audience Screen and NDI (``LP-Ghana-Live``) follow
Output Mode, resolution, Clear Text, typography, Lock Live and Restore Last.
Lower Third lyrics use built-in/transparent themes only with alpha 0 above the
bottom band. Song matches are tagged ``is_song`` so they never become fake
scripture verses in the Remote controller, emphasis worker or voice
navigation. Added 6 SongLibraryTests; 187/187 tests pass in BOTH workspace
and Desktop copies. Desktop files were backed up in
backup_before_songs_20261126_2210\.

SHARED-ENGINE SONGS LAYOUT (2026-11-26 22:42): the Songs tab now uses a clean
two-column layout. The left portrait panel is titled **Song Library** and
keeps the search field, category/language filter, + New Song / Edit / Delete /
Import Songs... / Import Folder... buttons and the song list. Above the right
workspace is a dedicated stanza strip whose buttons (Verse 1, Chorus, Bridge,
...) stage on single click and push Live on double-click; the active stanza
button is highlighted in gold. The right side is a resizable vertical
``QSplitter`` with titled **Preview** and **Live display** panels, both built
from the same ``AudienceStageBrowser`` engine as the Scripture workspace.

Both Songs panes receive the same theme and typography fan-out: the Songs
Preview is permanently Full Screen, while Songs Live display follows Output
Mode together with the main Live display, Audience Screen and NDI
(``LP-Ghana-Live``). Lower Third therefore stays built-in/transparent with alpha
0 above the bottom band. Staging and Live updates write to both the main and
Songs stage surfaces, so Scripture, Slides, Songs and NDI never disagree.
Added 2 layout/integration tests; 189/189 tests pass in BOTH workspace and
Desktop copies. Desktop files were backed up in
backup_before_songs_layout_20261126_2250\.

TWO-PANEL SONGS LAYOUT, DIRECT MAIN-STAGE ROUTING (2026-11-26 23:04): this
supersedes the nested Preview/Live splitter described above. The Songs tab is
again a clean two-panel workspace matching the uncluttered Scriptures tab:
left **Song Library**, right **Song Sections / Stanzas**. The nested
song_preview, song_live, song_splitter and stanza strip controls were removed.
Each stanza is now a selectable QFrame card; a single click stages it in the
main Preview, a double-click pushes it to the main Live display, and a
right-click menu allows Stage in Preview, Push Live and section-label override.
Labels are normalised to the canonical Verse 1, Chorus, Verse 2, Bridge and
Outro names where applicable.

Stanza actions write directly to the main `preview` and `live_display`
widgets; `_set_stage_preview()` and the Songs-specific theme/typography fan-out
were removed. `_refresh_stage_themes()` and `_apply_typography()` once again
target only the main Preview and Live panes, so Scripture, Slides, Songs,
direct monitor windows and NDI cannot disagree. Preview remains permanently
Full Screen; Live still follows Output Mode, Lower Third built-in themes only,
transparent upper canvas, bounds-safe text, resolution, Clear Text, typography,
Lock Live, Restore Last, emphasis, lyrics import and all voice navigation.
StanzaCard uses `clicked` / `doubleClicked` signals on the GUI thread, so no
worker mutates widgets. The two replaced layout tests became
`test_two_panels_stanza_cards_and_double_click_live()` and
`test_main_panes_follow_output_mode_and_typography()`; canonical section-label
coverage was added. Workspace suite: 189/189 OK. Deployed to Desktop with
old files preserved in backup_before_songs_two_panel_20261126_2304\; Desktop
py_compile is clean, the Desktop suite passed 189/189 in 46.288s, and SHA256
parity was confirmed for all four synced files.

COMMERCIAL STANDALONE PACKAGING PREPARATION (2026-11-28): a dependency-free
`paths.py` now centralises every frozen-build path decision. It checks
`getattr(sys, 'frozen', False)`, resolves read-only bundled resources from
`sys._MEIPASS` (falling back to the executable folder and then the project
root in development), and resolves writable data to
`%APPDATA%\LP_Ghana_AI_Studio` (or `~/LP_Ghana_AI_Studio`) only when frozen.
Starter songs, slide decks, view preferences and settings are copied once on
first run; missing or locked starter files never block startup. Development
paths remain exactly where the app and existing tests expect them, so no
installed/operator workflow changes.

The resolver was wired into the entry point and every module that writes or
resolves persistent state: `lp_ghana_ai_app.py`, `lp_ghana_studio.py`,
`songs_data.py`, `slides_data.py`, `studio_diagnostics.py`, `audience_themes.py`,
`verse_lookup.py`, `lp_ghana_unified.py`, `lp_ghana_listener.py`,
`lp_dispatcher.py`, `akan_bible_bridge.py` and `lp_ghana_embed.py`. This covers
preferences, song/slide JSON, crash/startup/shutdown/heartbeat logs, embedded
status JSON, Akan bridge logs, generated audience backgrounds and bundled
Bible/OpenLP/model resources. Read-only assets stay beside the executable;
writes no longer target `C:\Program Files\...`.

`LP_Ghana_AI_Studio.spec` is a clean PyInstaller `--onedir` build:
`venv\Scripts\python.exe -m PyInstaller --noconfirm --clean LP_Ghana_AI_Studio.spec`
produces `dist\LP_Ghana_AI_Studio\`. It includes hidden imports and data/binary
collection for PySide6, faster-whisper, CTranslate2, tokenizers, Hugging Face,
onnxruntime, NumPy, requests, openpyxl, sounddevice, audio/yaml support and
all local modules. Optional packages (PyQt6, cyndilib, soundfile, pyaudio) are
collected only if installed in the build environment, so a missing optional
dependency cannot break the build. `DEBUG_CONSOLE = True` gives a console for
first-build DLL diagnosis; `False` is the clean windowed release setting. The
spec prefers `assets/app.ico` and falls back to `assets/lp_ghana_icon.ico`.
Heavy unrelated stacks (torch, TensorFlow, matplotlib, Jupyter/IPython,
tkinter, pytest) are excluded for the 4 GB RAM / Celeron target.

`installer.iss` installs `dist\LP_Ghana_AI_Studio\*` to
`{autopf}\LP Ghana AI Studio`, creates Desktop and Start Menu shortcuts, uses
fast LZMA2 compression with solid compression, and registers a standard
uninstaller. Build the one-dir bundle first, then compile `installer.iss` with
Inno Setup 6+. Added six `FrozenPackagingTests` covering development-path
stability, frozen resource/user-data separation, first-run seeding without
overwriting user edits, relocated song/slide/theme/cache/log paths, and the
spec/installer declarations. Workspace suite: 195/195 OK in 46.075s. The
packaging files were deployed to Desktop with previously installed copies
preserved in backup_before_commercial_packaging_20261128_1418\. Desktop
py_compile is clean, the Desktop suite passed 195/195 in 48.274s, and SHA256
parity was confirmed for all 17 synced files.

A real PyInstaller one-dir build was then run with PyInstaller 6.22.3 and
completed successfully in 7m 11s. The built bundle was copied to
`C:\Users\DELL\Desktop\LP Ghana AI Studio\`, and the single Desktop shortcut
`LP Ghana AI Studio.lnk` now launches
`C:\Users\DELL\Desktop\LP Ghana AI Studio\LP Ghana AI Studio.exe` with the
bundle folder as its working directory. The previous shortcut file was backed
up in backup_before_commercial_packaging_20261128_1418\. The raw build output
also remains at `Desktop\LP Ghana AI\dist_commercial\LP_Ghana_AI_Studio\`.
Inno Setup is not installed on this machine, so no installer EXE was produced;
`installer.iss` is ready to compile when Inno Setup 6+ is available.

ONLINE BRIDGE UPDATE (2026-11-28 15:25): `C:\Users\DELL\Desktop\LP Ghana Online\`
was updated from the 2026-11-20 snapshot. Added the current `scripture_parser.py`
and `asr_decode.py`, and updated `language_gate.py` / `online_bridge.py` so
explicit references (`John 3:16`, `Yohane 3:16`, `John three sixteen`, chapter
commands), the AUTO-LIVE/PREVIEW command gate and repetition-loop rejection are
all available online. The shared parser was also fixed: spoken chapter+verse
words such as "three sixteen" now resolve to 3:16 instead of summing to 19,
while "twenty one" and "one hundred sixteen" still compose correctly. The
unified result dict now includes `intent` and `verse_inferred`. The online
folder was backed up first in `LP Ghana Online backup_20261128_1520\`. Offline
self-test passed for explicit refs, full verses, noise and repetition loops;
the full workspace suite still passed 195/195 in 64.298s, and the corrected
parser was synced to the Desktop app copy.
