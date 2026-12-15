
import System;
import System.IO;
import System.Text;
import System.Diagnostics;
import System.Collections;
import SLTMTitleCommon.Scripting;
import LogotypeLib;
import SLTScriptTools;

var script = new Script(titleRoot);

class SrtCue {
    var start: double = 0;
    var finish: double = 0;
    var text: String = String.Empty;
    function SrtCue(s: double, e: double, t: String) {
        start = s;
        finish = e;
        text = t;
    }
}

// v9 (14.12.2026): the backing picture was drawn at ~0.65 of its height (scaled to the text line, centred).
// Now <pp hs vs file> stretches it to the whole Back/Back1 area, and Back/Back1 get the ticker style (40 px) so the
// line does not limit the picture. Geometry unchanged: bar 368,983 1552x54 = clock plate rows y 983..1036.
// v8 (14.12.2026): bar and text field back to the clock plate rows y 983..1036 (54 px), same top and bottom edges as the clock.
// v7 (14.12.2026): bar and text field 10 px taller upwards (64 px, y 973..1037); font unchanged (Arial 25).
// v6 (14.12.2026): text LEFT-aligned (HAlignment 1), one line (UseWidth 0), Arial 25 style; the backing goes on at the first cue of a clip
// and stays on until the clip ends (one long element per clip, Back/Back1 alternate per clip) - no blinking between cues.
// v5 (14.12.2026): two text slots (Descr / Descr1) + two backing slots (Back / Back1), used in turn.
// The next cue is always loaded into the free slot while the current cue is still on screen, so LoadTask
// (which stops the element and puts it into ePreparing) never happens right before a start -> no skipped cues.
// The backing is a TEXT element whose task is a picture tag (same way the "новая_бегушка" ticker shows its
// BackPicture), so it starts and stops exactly like the subtitle text.
class Script extends SLTMTitleCommon.Scripting.ScriptBase {
    var _task: String = String.Empty;
    var _cues: ArrayList = new ArrayList();
    var _cueIndex: int = 0;            // index of the next cue to schedule
    var _clipStart: double = 0;
    var _clipDuration: double = 0;
    var _clipName: String = String.Empty;
    var _resetting: boolean = false;
    var _pendingStart: boolean = false;
    var _logPath: String = String.Empty;
    var _logCalls: int = 0;
    var _busy: boolean[] = new boolean[2];      // slot has a scheduled cue whose stop event has not arrived yet
    var _slotCue: int[] = new int[2];           // 1-based cue number in the slot (for the log)
    var _slotTask: int[] = new int[2];          // task id returned by LoadTask for the slot's text element
    var _slotStart: double[] = new double[2];
    var _slotStop: double[] = new double[2];
    var _lastSlot: int = 1;
    var _backFile: String = String.Empty;
    var _backNextTry: DateTime = DateTime.MinValue;
    var _styleFile: String = String.Empty;
    var _styleNextTry: DateTime = DateTime.MinValue;
    var _styleApplied: boolean = false;
    var _longCues: int = 0;
    var _styleSmall: String = String.Empty;     // fallback style with a smaller font for cues longer than 75 characters
    var _slotStyle: String[] = new String[2];   // style file currently set on each text slot
    var _backOn: boolean = false;               // backing already started for the current clip
    var _backSlot: int = 1;                     // Back/Back1 element used for the current clip
    var _prevBackEnd: double = -1;              // stop time of the previous clip's backing (soft clip change)

    private function Log(message: String): void {
        try {
            if (String.IsNullOrEmpty(_logPath))
                _logPath = Path.Combine(Path.GetTempPath(), "MetrSrt.log");
            // the log must not grow forever on a 24/7 machine (rotate at ~5 MB, keep one .old)
            _logCalls++;
            if (_logCalls % 200 == 1) {
                var logInfo: FileInfo = new FileInfo(_logPath);
                if (logInfo.Exists && logInfo.Length > 5000000) {
                    var oldLog: String = _logPath + ".old";
                    if (File.Exists(oldLog)) File.Delete(oldLog);
                    File.Move(_logPath, oldLog);
                }
            }
            var line: String = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + message + Environment.NewLine;
            File.AppendAllText(_logPath, line, Encoding.UTF8);
        } catch (logError) {
            Debug.WriteLine("MetrSrt LOG ERROR: " + logError);
        }
        Debug.WriteLine(message);
    }

    private function F(x: double): String {
        return x.ToString("F3", System.Globalization.CultureInfo.InvariantCulture);
    }

    function Script(obj) {
        super(obj);
        init();
    }

    private function TextOf(slot: int): TitleElementWrapper { return slot == 0 ? Descr : Descr1; }
    private function BackOf(slot: int): TitleElementWrapper { return slot == 0 ? Back : Back1; }
    private function SlotOfText(name: String): int {
        if (name == Descr.Name) return 0;
        if (name == Descr1.Name) return 1;
        return -1;
    }
    private function SlotOfBack(name: String): int {
        if (name == Back.Name) return 0;
        if (name == Back1.Name) return 1;
        return -1;
    }

    private function InitTextElem(e: TitleElementWrapper, fade: double, hAlign: int): void {
        e.SetTaskDummy(true);
        e.Props["Direction"] = 4;
        e.Props["OutDirection"] = 4;
        e.Props["Pause"] = 0;
        e.Props["Loop"] = 0;
        // 0 = centre (same mapping the ticker script uses: 0 -> hc/vc, 1 -> left/up, 2 -> right/down)
        e.Props["HAlignment"] = hAlign;
        e.Props["VAlignment"] = 0;
        e.Props["FadeIn"] = fade;
        e.Props["FadeOut"] = fade;
        e.Props["StayTime"] = -1;
        e.LoadTask(String.Empty, ETaskType.eTaskUnknown);
    }

    function init() {
        Log("MetrSrt v9: init entered");
        try {
            Main.SetTaskDummy(true);
            Main.Props["Direction"] = 4;
            Main.Props["OutDirection"] = 4;
            Main.Props["StayTime"] = -1;
            Main.Props["Pause"] = 0;
            Main.Props["FadeIn"] = 0.04;
            Main.Props["FadeOut"] = 0.04;
            Main.LoadTask(" ", ETaskType.eTaskText);
        } catch (em) {
            Log("Титры для слепых: Main init ERROR: " + em);
        }
        for (var s: int = 0; s < 2; s++) {
            try { InitTextElem(TextOf(s), 0.04, 1); } catch (et) { Log("Титры для слепых: text slot " + s + " init ERROR: " + et); }
            try { InitTextElem(BackOf(s), 0, 0); } catch (eb) { Log("Титры для слепых: back slot " + s + " init ERROR (subtitles continue without backing): " + eb); }
            _busy[s] = false; _slotCue[s] = 0; _slotTask[s] = 0; _slotStart[s] = -1; _slotStop[s] = -1;
        }
        ApplyStyle();
        ApplyBackStyle();
        Log("Титры для слепых: init OK; text=" + Descr.Name + "/" + Descr1.Name + "; back=" + Back.Name + "/" + Back1.Name +
            "; backFile=" + ResolveBackFile() + "; style=" + _styleFile);
    }

    override function GetTaskMask(): String {
        return "МЭТР subtitles (*.metrsrt)|*.metrsrt|";
    }
    override function GetTask(): String { return _task; }
    override function LoadTask(task: String): boolean {
        _task = task;
        Log("Титры для слепых: optional task=" + task);
        return true;
    }

    override public function GetTaskInfo(task: String): TaskInfoArgs {
        var info: TaskInfoArgs = new TaskInfoArgs();
        info.loopped = true;
        return info;
    }
    override public function GetPlayInfo(): PlayInfoArgs {
        var info: PlayInfoArgs = new PlayInfoArgs();
        Main.GetPlayInfo(&info);
        info.duration = 0;
        info.loopped = true;
        info.restTime = 0;
        info.restTimeAll = 0;
        return info;
    }

    override public function NeedBackGroundNotify(): boolean { return true; }

    // FDOnAir sends the absolute clip path in the raw <movie file="..."/> XML.
    private function ExtractMoviePathFromNotify(info: String): String {
        try {
            if (String.IsNullOrEmpty(info)) return String.Empty;
            var lowerInfo: String = info.ToLower();
            var p: int = lowerInfo.IndexOf("file=");
            if (p < 0) return String.Empty;
            p += 5;
            while (p < info.Length && Char.IsWhiteSpace(info[p])) p++;
            if (p >= info.Length) return String.Empty;
            var quote: String = info.Substring(p, 1);
            if (quote != "\"" && quote != "'") return String.Empty;
            p++;
            var q: int = info.IndexOf(quote, p);
            if (q <= p) return String.Empty;
            var path: String = info.Substring(p, q - p);
            path = path.Replace("&amp;", "&");
            path = path.Replace("&quot;", "\"");
            path = path.Replace("&apos;", "'");
            return path;
        } catch (e) {
            Log("Титры для слепых: movie path extraction ERROR: " + e);
        }
        return String.Empty;
    }

    private function ParseTime(value: String): double {
        var v: String = value.Trim();
        var settingsPos: int = v.IndexOf(' ');
        if (settingsPos >= 0) v = v.Substring(0, settingsPos);
        v = v.Replace(',', '.');
        var parts: String[] = v.Split(':');
        if (parts.Length != 3) throw new Exception("Bad SRT time: " + value);
        var secPart: String = parts[2];
        var dot: int = secPart.IndexOf('.');
        var wholeSeconds: String = secPart;
        var fraction: String = String.Empty;
        if (dot >= 0) {
            wholeSeconds = secPart.Substring(0, dot);
            fraction = secPart.Substring(dot + 1);
        }
        var hh: double = double.Parse(parts[0], System.Globalization.CultureInfo.InvariantCulture);
        var mm: double = double.Parse(parts[1], System.Globalization.CultureInfo.InvariantCulture);
        var ss: double = double.Parse(wholeSeconds, System.Globalization.CultureInfo.InvariantCulture);
        var ms: double = 0;
        if (fraction.Length > 0) {
            while (fraction.Length < 3) fraction += "0";
            if (fraction.Length > 3) fraction = fraction.Substring(0, 3);
            ms = double.Parse(fraction, System.Globalization.CultureInfo.InvariantCulture) / 1000.0;
        }
        return hh * 3600.0 + mm * 60.0 + ss + ms;
    }

    private function AddCue(start: double, finish: double, text: String): void {
        var clean: String = text.Trim();
        // one line per cue: line breaks / tabs / repeated spaces become a single space
        clean = clean.Replace("\r", " ").Replace("\n", " ").Replace("\t", " ");
        while (clean.IndexOf("  ") >= 0) clean = clean.Replace("  ", " ");
        if (finish <= start || clean.Length == 0) return;
        if (clean.Length > 75) _longCues++;
        _cues.Add(new SrtCue(start, finish, clean));
    }

    private function ReadSrt(srtPath: String): boolean {
        var reader: StreamReader = null;
        try {
            _cues.Clear();
            _longCues = 0;
            // FileShare.ReadWrite: a reviewer saving the file at that moment does not block the read
            var shareMode: FileShare = FileShare.ReadWrite | FileShare.Delete;
            var fileStream: FileStream = new FileStream(srtPath, FileMode.Open, FileAccess.Read, shareMode);
            reader = new StreamReader(fileStream, Encoding.UTF8, true);
            var line: String;
            var cueStart: double = -1;
            var cueEnd: double = -1;
            var textBuffer: StringBuilder = new StringBuilder();
            while ((line = reader.ReadLine()) != null) {
                line = line.Trim();
                var arrow: int = line.IndexOf("-->");
                if (arrow >= 0) {
                    if (cueStart >= 0) AddCue(cueStart, cueEnd, textBuffer.ToString());
                    cueStart = ParseTime(line.Substring(0, arrow));
                    cueEnd = ParseTime(line.Substring(arrow + 3));
                    textBuffer.Length = 0;
                } else if (cueStart >= 0) {
                    if (line.Length == 0) {
                        AddCue(cueStart, cueEnd, textBuffer.ToString());
                        cueStart = -1;
                        cueEnd = -1;
                        textBuffer.Length = 0;
                    } else {
                        if (textBuffer.Length > 0) textBuffer.Append(" ");
                        textBuffer.Append(line);
                    }
                }
            }
            if (cueStart >= 0) AddCue(cueStart, cueEnd, textBuffer.ToString());
            Log("Титры для слепых: parsed " + _cues.Count + " cues from " + srtPath +
                (_longCues > 0 ? "; WARNING " + _longCues + " cue(s) longer than 75 characters will not fit one line" : ""));
            return _cues.Count > 0;
        } catch (e) {
            Log("Титры для слепых: READ ERROR " + srtPath + " : " + e);
            _cues.Clear();
            return false;
        } finally {
            if (reader != null) reader.Close();
        }
    }

    private function FindSrtForVideo(videoPath: String): String {
        if (String.IsNullOrEmpty(videoPath)) return String.Empty;
        try {
            var exact: String = Path.ChangeExtension(videoPath, ".metrsrt");
            Log("Титры для слепых: check exact candidate=" + exact + "; exists=" + File.Exists(exact));
            if (File.Exists(exact)) return exact;
            var folder: String = Path.GetDirectoryName(videoPath);
            var stem: String = Path.GetFileNameWithoutExtension(videoPath);
            if (stem.EndsWith("_титры", StringComparison.OrdinalIgnoreCase)) {
                stem = stem.Substring(0, stem.Length - 6);
                var sibling: String = Path.Combine(folder, stem + ".metrsrt");
                Log("Титры для слепых: check no-burn-suffix candidate=" + sibling + "; exists=" + File.Exists(sibling));
                if (File.Exists(sibling)) return sibling;
            }
            if (!String.IsNullOrEmpty(_task) && File.Exists(_task)) {
                var taskStem: String = Path.GetFileNameWithoutExtension(_task);
                var videoStem: String = Path.GetFileNameWithoutExtension(videoPath);
                if (videoStem.EndsWith("_титры", StringComparison.OrdinalIgnoreCase))
                    videoStem = videoStem.Substring(0, videoStem.Length - 6);
                if (String.Equals(taskStem, videoStem, StringComparison.OrdinalIgnoreCase)) return _task;
            }
        } catch (e) {
            Log("Титры для слепых: path error: " + e);
        }
        return String.Empty;
    }

    // ---- look: ticker style file with a smaller font (local copy, Arial 25 px), then the ticker's own files ----
    private function ResolveStyleFile(): String {
        if (!String.IsNullOrEmpty(_styleFile)) return _styleFile;
        if (DateTime.Now < _styleNextTry) return String.Empty;
        _styleNextTry = DateTime.Now.AddSeconds(30);
        try {
            var s1: String = "C:\\SoftLab-NSK\\Титр\\Титры для слепых Arial25.efc";
            var s2: String = "C:\\SoftLab-NSK\\Титр\\Бегущая строка maxima 2025.efc";
            var s3: String = "W:\\Оформление эфира\\Стили\\Бегущая строка maxima 2025.efc";
            if (File.Exists(s1)) _styleFile = s1;
            else if (File.Exists(s2)) { _styleFile = s2; Log("Титры для слепых: WARNING small-font style not found, using ticker style 40 px (may not fit one line): " + s2); }
            else if (File.Exists(s3)) { _styleFile = s3; Log("Титры для слепых: WARNING small-font style not found, using ticker style 40 px (may not fit one line): " + s3); }
            else Log("Титры для слепых: style file NOT FOUND (checked " + s1 + ", " + s2 + ", " + s3 + "); default font is used");
        } catch (e) {
            Log("Титры для слепых: style resolve ERROR: " + e);
        }
        return _styleFile;
    }

    private function ApplyStyle(): void {
        try {
            var sf: String = ResolveStyleFile();
            if (String.IsNullOrEmpty(sf)) return;
            for (var s: int = 0; s < 2; s++) {
                var e: TitleElementWrapper = TextOf(s);
                e.Props["StyleFile"] = sf;
                e.Props["StyleIndex"] = 0;
                _slotStyle[s] = sf;
            }
            _styleApplied = true;
            var small: String = "C:\\SoftLab-NSK\\Титр\\Титры для слепых Arial21.efc";
            if (File.Exists(small)) _styleSmall = small;
            Log("Титры для слепых: style applied: " + sf + " (style 0)");
        } catch (e2) {
            Log("Титры для слепых: ApplyStyle ERROR: " + e2);
        }
    }

    // v9: the backing elements get the ticker style (Arial 40) so that the text line is not smaller than the bar;
    // the subtitle text keeps Arial 25 (Arial 21 for long cues).
    private function ApplyBackStyle(): void {
        try {
            var b1: String = "C:\\SoftLab-NSK\\Титр\\Бегущая строка maxima 2025.efc";
            var b2: String = "W:\\Оформление эфира\\Стили\\Бегущая строка maxima 2025.efc";
            var bf: String = File.Exists(b1) ? b1 : (File.Exists(b2) ? b2 : String.Empty);
            if (String.IsNullOrEmpty(bf)) { Log("Титры для слепых: WARNING ticker style for backing not found (checked " + b1 + ", " + b2 + ")"); return; }
            for (var s: int = 0; s < 2; s++) {
                var e: TitleElementWrapper = BackOf(s);
                e.Props["StyleFile"] = bf;
                e.Props["StyleIndex"] = 0;
            }
            Log("Титры для слепых: backing style applied: " + bf + " (style 0)");
        } catch (e3) {
            Log("Титры для слепых: ApplyBackStyle ERROR: " + e3);
        }
    }

    // ---- backing: cropped bar PNG, region has exactly the PNG size ----
    private function ResolveBackFile(): String {
        if (!String.IsNullOrEmpty(_backFile)) return _backFile;
        if (DateTime.Now < _backNextTry) return String.Empty;
        _backNextTry = DateTime.Now.AddSeconds(30);
        try {
            var c1: String = "C:\\SoftLab-NSK\\Титр\\Плашка титры для слепых v9.png";
            var c2: String = "W:\\Оформление Эфира\\МЭТР HD\\Плашка титры для слепых v9.png";
            if (File.Exists(c1)) _backFile = c1;
            else if (File.Exists(c2)) _backFile = c2;
            else Log("Титры для слепых: backing PNG NOT FOUND (checked " + c1 + " and " + c2 + ")");
        } catch (e) {
            Log("Титры для слепых: backing resolve ERROR: " + e);
        }
        return _backFile;
    }

    // Markup like the AdvMixPS2 ticker BackPicture, but hs vs = stretch the picture to the full width and height of the element
    // (hc vc would keep the picture at line-scaled size, which made the bar ~0.65 of the element height).
    private function BackTask(e: TitleElementWrapper, file: String): String {
        var w: int = 1552;
        var h: int = 54;
        try {
            var size: int[] = int[](e.Props["Size"]);
            w = size[0];
            h = size[1];
        } catch (ignore) { }
        return "<pb 255,0,0,0><sa " + h + "><pp hs vs " + file + "><ls " + w + ">";
    }

    private function OtherBusyStop(slot: int): double {
        var o: int = 1 - slot;
        return _busy[o] ? _slotStop[o] : -1;
    }

    // Load the next cue into the given (free) slot and schedule its start/stop. Returns false when no cue is left.
    private function ScheduleCue(slot: int, now: double): boolean {
        try {
            while (_cueIndex < _cues.Count) {
                var cue: SrtCue = (SrtCue)(_cues[_cueIndex]);
                var num: int = _cueIndex + 1;
                _cueIndex++;
                if (cue.start >= _clipDuration) {
                    Log("Титры для слепых: cue " + num + "/" + _cues.Count + " SKIPPED: starts after clip end (" + F(cue.start) + " >= " + F(_clipDuration) + ")");
                    continue;
                }
                var startAt: double = _clipStart + cue.start;
                var endRel: double = cue.finish;
                if (endRel > _clipDuration) endRel = _clipDuration;
                // never overlap the following cue (both slots show at the same place)
                if (_cueIndex < _cues.Count) {
                    var nx: SrtCue = (SrtCue)(_cues[_cueIndex]);
                    if (nx.start > cue.start && nx.start < endRel) endRel = nx.start;
                }
                var stopAt: double = _clipStart + endRel;
                var late: double = 0;
                if (startAt < now) { late = now - startAt; startAt = now; }
                var other: double = OtherBusyStop(slot);
                if (other > 0 && startAt < other) startAt = other;
                if (stopAt - startAt < 0.2) {
                    Log("Титры для слепых: cue " + num + "/" + _cues.Count + " SKIPPED: no time left (start " + F(startAt) + ", stop " + F(stopAt) + ", late " + F(late) + ")");
                    continue;
                }
                if (!_styleApplied) { ApplyStyle(); ApplyBackStyle(); }
                var t: TitleElementWrapper = TextOf(slot);
                SetCueStyle(slot, cue.text, num);
                var id: int = t.LoadTask(cue.text, ETaskType.eTaskText);
                t.Start(startAt, 0);
                t.Stop(stopAt, 0);
                _busy[slot] = true;
                _slotCue[slot] = num;
                _slotTask[slot] = id;
                _slotStart[slot] = startAt;
                _slotStop[slot] = stopAt;
                _lastSlot = slot;
                Log("Титры для слепых: cue " + num + "/" + _cues.Count + " SCHEDULED slot " + slot + " (" + t.Name + ", task " + id + ") " +
                    F(startAt) + ".." + F(stopAt) + " lead " + F(startAt - now) + "s" + (late > 0 ? " LATE " + F(late) + "s" : "") +
                    " len " + cue.text.Length + ": " + (cue.text.Length > 40 ? cue.text.Substring(0, 40) + "…" : cue.text));
                EnsureBack(startAt, num);
                return true;
            }
        } catch (e) {
            Log("Титры для слепых: schedule ERROR: " + e);
        }
        return false;
    }

    // One long backing per clip: started with the first cue, stopped at the clip end (or aborted on a jump / group stop).
    private function EnsureBack(cueStart: double, num: int): void {
        if (_backOn) return;
        try {
            var f: String = ResolveBackFile();
            if (String.IsNullOrEmpty(f)) return;
            var startAt: double = cueStart;
            // soft clip change: continue right where the previous clip's backing ends, so there is no gap
            if (_prevBackEnd > 0 && startAt > _prevBackEnd && startAt - _prevBackEnd <= 1.5) startAt = _prevBackEnd;
            var stopAt: double = _clipStart + _clipDuration;
            if (stopAt - startAt < 0.2) return;
            _backSlot = 1 - _backSlot;
            var b: TitleElementWrapper = BackOf(_backSlot);
            var id: int = b.LoadTask(BackTask(b, f), ETaskType.eTaskText);
            b.Start(startAt, 0);
            b.Stop(stopAt, 0);
            _backOn = true;
            Log("Титры для слепых: back ON for clip " + _clipName + " from cue " + num + " SCHEDULED slot " + _backSlot + " (" + b.Name + ", task " + id + ") " + F(startAt) + ".." + F(stopAt) + " (clip end)");
        } catch (e) {
            Log("Титры для слепых: EnsureBack ERROR: " + e);
        }
    }

    // Safety net: a cue longer than 75 characters gets the smaller style instead of wrapping / running off the bar.
    private function SetCueStyle(slot: int, text: String, num: int): void {
        try {
            if (String.IsNullOrEmpty(_styleFile)) return;
            var want: String = (text.Length > 75 && !String.IsNullOrEmpty(_styleSmall)) ? _styleSmall : _styleFile;
            if (_slotStyle[slot] == want) return;
            var e: TitleElementWrapper = TextOf(slot);
            e.Props["StyleFile"] = want;
            e.Props["StyleIndex"] = 0;
            _slotStyle[slot] = want;
            Log("Титры для слепых: cue " + num + " (" + text.Length + " chars) style " + Path.GetFileName(want) + " on slot " + slot);
        } catch (e2) {
            Log("Титры для слепых: SetCueStyle ERROR: " + e2);
        }
    }

    // Fill free slots with the next cues, keeping the order (slots are used in turn).
    private function FillSlots(now: double): void {
        for (var k: int = 0; k < 2; k++) {
            var s: int = 1 - _lastSlot;
            if (_busy[s]) s = _lastSlot;
            if (_busy[s]) return;
            if (!ScheduleCue(s, now)) {
                if (!_busy[0] && !_busy[1]) Log("Титры для слепых: all cues completed for " + _clipName);
                return;
            }
        }
    }

    private function AnyBusy(): boolean { return _busy[0] || _busy[1]; }
    private function LastBusyStop(): double {
        var m: double = -1;
        for (var s: int = 0; s < 2; s++) if (_busy[s] && _slotStop[s] > m) m = _slotStop[s];
        return m;
    }

    private function ResetSequence(): void {
        _resetting = true;
        _pendingStart = false;
        for (var s: int = 0; s < 2; s++) {
            try { TextOf(s).Abort(0); } catch (e1) { Log("Титры для слепых: text Abort: " + e1); }
            try { BackOf(s).Abort(0); } catch (e2) { Log("Титры для слепых: back Abort: " + e2); }
            _busy[s] = false; _slotCue[s] = 0; _slotTask[s] = 0; _slotStart[s] = -1; _slotStop[s] = -1;
        }
        if (_backOn) Log("Титры для слепых: back OFF (abort: jump / clip change / group stop)");
        _backOn = false;
        _prevBackEnd = -1;
        _cues.Clear();
        _cueIndex = 0;
        _clipStart = 0;
        _clipDuration = 0;
        _resetting = false;
    }

    // Soft reset (next clip follows without a jump): cues already on screen keep running to their own stop.
    private function SoftReset(): void {
        _pendingStart = false;
        // the previous clip's backing keeps running to its own stop (= old clip end)
        _prevBackEnd = _backOn ? _clipStart + _clipDuration : -1;
        _backOn = false;
        _cues.Clear();
        _cueIndex = 0;
        _clipStart = 0;
        _clipDuration = 0;
    }

    override public function OnBackGroundNotify(info: String): boolean {
        Log("Титры для слепых: OnBackGroundNotify RAW=" + info);
        try {
            var notifyParser: NotifyParser = new NotifyParser();
            notifyParser.UpdateNotifyInfo(info);
            var softChange: boolean = false;
            if (notifyParser.NotifyType == 1 && (AnyBusy() || _backOn) && _clipDuration > 0) {
                var oldEnd: double = _clipStart + _clipDuration;
                var newStart: double = notifyParser.startTime;
                var lastStop: double = AnyBusy() ? LastBusyStop() : oldEnd;
                if (newStart >= oldEnd - 0.3 && lastStop <= newStart + 0.3) softChange = true;
            }
            if (softChange) {
                Log("Титры для слепых: soft clip change (cue on screen keeps running to " + F(LastBusyStop()) + ")");
                SoftReset();
            } else {
                ResetSequence();
            }
            if (notifyParser.NotifyType != 1) {
                Log("Титры для слепых: ignored notify type=" + notifyParser.NotifyType);
                return true;
            }
            var parserVideoName: String = notifyParser.GetBckgrFileName();
            var videoPath: String = ExtractMoviePathFromNotify(info);
            if (String.IsNullOrEmpty(videoPath)) {
                Log("Титры для слепых: full path was not present in raw notification; fallback to parser basename=" + parserVideoName);
                videoPath = parserVideoName;
            }
            _clipStart = notifyParser.startTime;
            _clipDuration = notifyParser.fileDuration;
            _clipName = Path.GetFileName(videoPath);
            Log("Титры для слепых: moviePath=" + videoPath + "; parserName=" + parserVideoName + "; start=" + _clipStart + "; duration=" + _clipDuration);
            var srtPath: String = FindSrtForVideo(videoPath);
            if (String.IsNullOrEmpty(srtPath)) {
                Log("Титры для слепых: METRSRT NOT FOUND for " + videoPath);
                return true;
            }
            Log("Титры для слепых: using METRSRT " + srtPath);
            if (!ReadSrt(srtPath)) {
                Log("Титры для слепых: no valid cues in " + srtPath);
                return true;
            }
            var status: SLTMRunTimeStatus = GetStatus();
            Log("Титры для слепых: title status=" + status + "; cues=" + _cues.Count + (softChange ? "; soft" : ""));
            if (status == SLTMRunTimeStatus.eRunning || status == SLTMRunTimeStatus.eStopping) {
                FillSlots(_clipStart);
            } else {
                _pendingStart = true;
                Log("Титры для слепых: waiting for Main start event");
            }
        } catch (e) {
            Log("Титры для слепых: OnBackGroundNotify ERROR: " + e);
        }
        return true;
    }

    override function Start(atStart: double, fadeDuration: double): boolean {
        try { Main.Start(atStart, fadeDuration); return true; }
        catch (e) { Log("Титры для слепых: Start ERROR: " + e); }
        return false;
    }
    override function Stop(atStop: double, fadeDuration: double): boolean {
        try { Main.Stop(atStop, fadeDuration); return true; }
        catch (e) { Log("Титры для слепых: Stop ERROR: " + e); }
        return false;
    }
    override function Abort(fadeDuration: double): boolean {
        try { ResetSequence(); Main.Abort(fadeDuration); return true; }
        catch (e) { Log("Титры для слепых: Abort ERROR: " + e); }
        return false;
    }
    override function GetStatus(): SLTMRunTimeStatus { return Main.Status; }

    override function OnElementStart(name: String, index: int, id: int, time: double, firstStopTime: double, stopTime: double, text: String) {
        try {
            if (name == Main.Name) {
                if (_pendingStart) {
                    Log("Титры для слепых: Main started at " + F(time) + "; starting cues");
                    _pendingStart = false;
                    FillSlots(time);
                }
                return;
            }
            var s: int = SlotOfText(name);
            if (s >= 0) {
                Log("Титры для слепых: cue " + _slotCue[s] + " SHOWN slot " + s + " (task " + id + ") at " + F(time) + " (planned " + F(_slotStart[s]) + ", delay " + F(time - _slotStart[s]) + ")");
                return;
            }
            var b: int = SlotOfBack(name);
            if (b >= 0) Log("Титры для слепых: back SHOWN slot " + b + " (task " + id + ") at " + F(time));
        } catch (e) {
            Log("Титры для слепых: OnElementStart ERROR: " + e);
        }
    }

    override function OnElementStop(name: String, index: int, id: int, time: double, text: String) {
        try {
            var s: int = SlotOfText(name);
            if (s >= 0) {
                if (_resetting) return;
                if (!_busy[s]) { Log("Титры для слепых: stop event for idle slot " + s + " (task " + id + ") at " + F(time) + " ignored"); return; }
                // a late stop event of an aborted/replaced task must not free a slot that holds a new cue
                if (id != _slotTask[s] && time < _slotStop[s] - 0.3) {
                    Log("Титры для слепых: STALE stop event slot " + s + " (task " + id + ", current task " + _slotTask[s] + ") at " + F(time) + " ignored");
                    return;
                }
                Log("Титры для слепых: cue " + _slotCue[s] + " HIDDEN slot " + s + " (task " + id + ") at " + F(time) + " (planned " + F(_slotStop[s]) + ")");
                _busy[s] = false;
                FillSlots(time);
                return;
            }
            var b: int = SlotOfBack(name);
            if (b >= 0) { Log("Титры для слепых: back HIDDEN slot " + b + " (task " + id + ") at " + F(time)); return; }
            if (name == Main.Name && !_resetting) {
                Log("Титры для слепых: Main stopped at " + F(time) + "; reset");
                ResetSequence();
            }
        } catch (e) {
            Log("Титры для слепых: OnElementStop ERROR: " + e);
        }
    }
}
