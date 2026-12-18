# Draws on top of the whole screen, like a pen sketching an explanation, then fades away.
# Clicks go straight through it. A new sketch replaces the one before.
#
# Shapes are JSON (coordinates are screen pixels, the same ones look.ps1 prints):
#   {"type":"circle", "at":[x,y], "r":40}            or "rx"/"ry" for an oval
#   {"type":"arrow",  "from":[x,y], "to":[x,y]}
#   {"type":"line",   "from":[x,y], "to":[x,y]}
#   {"type":"rect",   "x":0, "y":0, "w":100, "h":50}
#   {"type":"path",   "points":[[x,y],[x,y],...]}      free-hand stroke
#   {"type":"text",   "at":[x,y], "text":"Click here"}  label in a little pill
#   {"type":"point",  "at":[x,y], "label":"Save"}       Clicky-style pointer: flies from your cursor
#                                                       in an arc and lands with its tip on (x,y)
#   {"type":"highlight", "x":0, "y":0, "w":100, "h":24} marker sweep over a block of text
# Optional on any shape: "color":"#RRGGBB", "width":4.
#
#   sketch.ps1 -Spec '[{"type":"circle","at":[700,400],"r":50},{"type":"text","at":[760,330],"text":"This one"}]'
#   sketch.ps1 -File shapes.json -Seconds 12
#   sketch.ps1 -Clear
param([string]$Spec, [string]$File, [double]$Seconds = 10, [switch]$Clear, [switch]$Child)
# Pointing at the screen means Claude is looking: light up the eyes in the status bar.
if (-not $Child -and -not $Clear) { Set-Content -Path (Join-Path $PSScriptRoot 'looking.stamp') -Value (Get-Date -Format o) -ErrorAction SilentlyContinue }

$pidFile = Join-Path $env:TEMP 'claude-sketch.pid'

function Stop-Previous {
    if (Test-Path $pidFile) {
        $old = Get-Content $pidFile -ErrorAction SilentlyContinue
        if ($old -and $old -ne "$PID") { Stop-Process -Id ([int]$old) -Force -ErrorAction SilentlyContinue }
        Remove-Item $pidFile -ErrorAction SilentlyContinue
    }
}

if ($Clear) { Stop-Previous; return }

# Hand the drawing to a hidden background copy, so the caller returns at once.
if (-not $Child) {
    if (-not $File) {
        if (-not $Spec) { throw 'Give -Spec or -File.' }
        $File = Join-Path $env:TEMP ("claude-sketch-{0}.json" -f [guid]::NewGuid().ToString('N'))
        Set-Content -Path $File -Value $Spec -Encoding UTF8
    }
    $null = Get-Content $File -Raw | ConvertFrom-Json   # fail here, visibly, on bad JSON
    Start-Process powershell.exe -WindowStyle Hidden -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"",
        '-File', "`"$File`"", '-Seconds', $Seconds, '-Child')
    'sketch started'
    return
}

Stop-Previous
Set-Content -Path $pidFile -Value $PID

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
# Work in real screen pixels (display scaling off for this process), the same ones look.ps1 reports.
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class SketchDpi {
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr h);
    [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr h, IntPtr dc);
    [DllImport("gdi32.dll")] static extern int GetDeviceCaps(IntPtr dc, int i);
    public static double Scale() {
        IntPtr dc = GetDC(IntPtr.Zero);
        int real = GetDeviceCaps(dc, 118), seen = GetDeviceCaps(dc, 8);
        ReleaseDC(IntPtr.Zero, dc);
        return seen > 0 ? (double)real / seen : 1;
    }
}
"@
[void][SketchDpi]::SetProcessDPIAware()
$cur = [System.Windows.Forms.Cursor]::Position
Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing @"
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Windows.Forms;

public class SketchShape {
    public string Kind;          // stroke, arrow, text, point or highlight
    public PointF[] Pts;
    public string Text;
    public Color Col;
    public float Width;
}

public class Sketch : Form {
    List<SketchShape> shapes;
    double hold;
    System.Diagnostics.Stopwatch clock = new System.Diagnostics.Stopwatch();
    Timer tick = new Timer();
    bool still;
    const double DrawTime = 0.75, Gap = 0.15, FadeTime = 0.7;
    public static PointF Start;   // where the pointer takes off from (the user's cursor)
    public static float Zoom = 1; // display scaling: input coordinates are multiplied by this
    static Random rnd = new Random();

    public Sketch(List<SketchShape> s, double holdSeconds) {
        shapes = s; hold = holdSeconds;
        FormBorderStyle = FormBorderStyle.None; ShowInTaskbar = false; StartPosition = FormStartPosition.Manual;
        Bounds = Screen.PrimaryScreen.Bounds;
        tick.Interval = 15; tick.Tick += OnTick;
    }
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams {
        // layered, click-through, tool window, topmost, no-activate
        get { CreateParams p = base.CreateParams; p.ExStyle |= 0x80000 | 0x20 | 0x80 | 0x8 | 0x08000000; return p; }
    }
    protected override void OnShown(EventArgs e) { base.OnShown(e); clock.Start(); tick.Start(); }

    // ---- shape builders (slight wobble so it looks hand-drawn) ----
    static float J(float a) { return (float)(rnd.NextDouble() * 2 - 1) * a; }
    public static PointF[] Line(float x1, float y1, float x2, float y2) {
        int n = 30; PointF[] p = new PointF[n + 1];
        float bow = J(6);
        float dx = x2 - x1, dy = y2 - y1, len = (float)Math.Sqrt(dx * dx + dy * dy) + 0.001f;
        for (int i = 0; i <= n; i++) {
            float t = (float)i / n, b = bow * (float)Math.Sin(Math.PI * t);
            p[i] = new PointF(x1 + dx * t - dy / len * b, y1 + dy * t + dx / len * b);
        }
        return p;
    }
    public static PointF[] Ellipse(float cx, float cy, float rx, float ry) {
        int n = 90; PointF[] p = new PointF[n + 1];
        double start = -Math.PI / 2 + J(0.4f), sweep = 2 * Math.PI * 1.08;   // overshoot like a real pen
        float wob = J(0.05f);
        for (int i = 0; i <= n; i++) {
            double t = (double)i / n, a = start + sweep * t;
            float k = 1 + wob * (float)Math.Sin(a * 2) + 0.04f * (float)t;
            p[i] = new PointF(cx + rx * k * (float)Math.Cos(a), cy + ry * k * (float)Math.Sin(a));
        }
        return p;
    }
    public static PointF[] Rect(float x, float y, float w, float h) {
        List<PointF> p = new List<PointF>();
        p.AddRange(Line(x, y, x + w, y)); p.AddRange(Line(x + w, y, x + w, y + h));
        p.AddRange(Line(x + w, y + h, x, y + h)); p.AddRange(Line(x, y + h, x, y + 2));
        return p.ToArray();
    }
    public static PointF[] Path(float[] xy) {
        List<PointF> p = new List<PointF>();
        for (int i = 0; i + 3 < xy.Length; i += 2) {
            PointF[] seg = Line(xy[i], xy[i + 1], xy[i + 2], xy[i + 3]);
            for (int j = (i == 0 ? 0 : 1); j < seg.Length; j++) p.Add(seg[j]);
        }
        return p.ToArray();
    }

    // ---- animation ----
    static double Ease(double t) { return 1 - Math.Pow(1 - t, 3); }

    void OnTick(object s, EventArgs e) {
        double t = clock.Elapsed.TotalSeconds;
        double drawn = shapes.Count * (DrawTime + Gap);
        double alpha = 1;
        if (t > drawn + hold) alpha = 1 - (t - drawn - hold) / FadeTime;
        if (alpha <= 0) { tick.Stop(); Close(); Application.ExitThread(); return; }
        bool nowStill = t > drawn && alpha >= 1;
        if (nowStill && still && !HasPointer()) return;    // nothing moves while it is just holding
        still = nowStill;
        Render(t, alpha);
    }

    void Render(double t, double alpha) {
        int w = Width, h = Height;
        using (Bitmap bmp = new Bitmap(w, h, System.Drawing.Imaging.PixelFormat.Format32bppPArgb)) {
            using (Graphics g = Graphics.FromImage(bmp)) {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
                g.ScaleTransform(Zoom, Zoom);
                for (int i = 0; i < shapes.Count; i++) {
                    double local = (t - i * (DrawTime + Gap)) / DrawTime;
                    if (local <= 0) continue;
                    if (shapes[i].Kind == "point") {
                        if (local >= 1 && shapes[i].Text != null) {
                            SketchShape lab = new SketchShape { Kind = "text", Col = shapes[i].Col, Text = shapes[i].Text,
                                Pts = new PointF[] { new PointF(shapes[i].Pts[0].X + 16, shapes[i].Pts[0].Y + 14) } };
                            DrawLabel(g, lab, (float)Math.Min(1, (local - 1) * DrawTime / 0.3));
                        }
                        continue;
                    }
                    DrawShape(g, shapes[i], (float)Ease(Math.Min(1, local)));
                }
                DrawPointer(g, t);
            }
            Push(bmp, alpha);
        }
    }

    bool HasPointer() { foreach (SketchShape s in shapes) if (s.Kind == "point") return true; return false; }

    // Clicky-style pointer: a glowing triangle that arcs from the cursor to each target, tilts along its path,
    // swells mid-flight, then settles pointing up-left with its tip on the target and bobs gently.
    void DrawPointer(Graphics g, double t) {
        const double Rest = -3 * Math.PI / 4;
        PointF from = Start, pos = Start; double ang = Rest; float scale = 1; bool any = false, landed = true;
        Color col = Color.FromArgb(217, 119, 87);
        for (int i = 0; i < shapes.Count; i++) {
            if (shapes[i].Kind != "point") continue;
            any = true; col = shapes[i].Col;
            PointF to = shapes[i].Pts[0];
            double local = (t - i * (DrawTime + Gap)) / DrawTime;
            if (local <= 0) break;
            if (local >= 1) { from = to; pos = to; ang = Rest; scale = 1; continue; }
            double e = local < 0.5 ? 4 * local * local * local : 1 - Math.Pow(-2 * local + 2, 3) / 2;   // ease in-out
            float dx = to.X - from.X, dy = to.Y - from.Y, dist = (float)Math.Sqrt(dx * dx + dy * dy);
            PointF c = new PointF((from.X + to.X) / 2, (from.Y + to.Y) / 2 - Math.Min(180, dist * 0.35f));
            float u = (float)e, v = 1 - u;
            pos = new PointF(v * v * from.X + 2 * v * u * c.X + u * u * to.X, v * v * from.Y + 2 * v * u * c.Y + u * u * to.Y);
            float tx = 2 * v * (c.X - from.X) + 2 * u * (to.X - c.X), ty = 2 * v * (c.Y - from.Y) + 2 * u * (to.Y - c.Y);
            double travel = Math.Atan2(ty, tx);
            double blend = Math.Max(0, (e - 0.75) / 0.25);
            double diff = Math.Atan2(Math.Sin(Rest - travel), Math.Cos(Rest - travel));
            ang = travel + diff * blend;
            scale = 1 + 0.5f * (float)Math.Sin(Math.PI * e);
            landed = false;
            break;
        }
        if (!any) return;
        if (landed) pos = new PointF(pos.X + 1.5f * (float)Math.Sin(t * 3), pos.Y + 2f * (float)Math.Sin(t * 4));

        GraphicsState st = g.Save();
        g.TranslateTransform(pos.X, pos.Y);
        g.RotateTransform((float)(ang * 180 / Math.PI));
        g.ScaleTransform(scale, scale);
        PointF[] tri = { new PointF(0, 0), new PointF(-24, -11), new PointF(-18, 0), new PointF(-24, 11) };
        using (GraphicsPath p = new GraphicsPath()) {
            p.AddPolygon(tri);
            using (Pen glow = new Pen(Color.FromArgb(70, col), 10)) { glow.LineJoin = LineJoin.Round; g.DrawPath(glow, p); }
            using (SolidBrush b = new SolidBrush(col)) g.FillPath(b, p);
            using (Pen rim = new Pen(Color.FromArgb(230, 255, 255, 255), 1.5f)) { rim.LineJoin = LineJoin.Round; g.DrawPath(rim, p); }
        }
        g.Restore(st);
    }

    static void DrawShape(Graphics g, SketchShape s, float k) {
        if (s.Kind == "text") { DrawLabel(g, s, k); return; }
        if (s.Kind == "highlight") {
            // Marker sweep left to right: Pts[0] = top-left, Pts[1] = (w, h).
            float x = s.Pts[0].X, y = s.Pts[0].Y, w = s.Pts[1].X * k, h = s.Pts[1].Y;
            if (w < 1) return;
            using (GraphicsPath p = new GraphicsPath()) {
                float d = Math.Min(10, h);
                p.AddArc(x - 3, y - 2, d, d, 180, 90); p.AddArc(x + w + 3 - d, y - 2, d, d, 270, 90);
                p.AddArc(x + w + 3 - d, y + h + 2 - d, d, d, 0, 90); p.AddArc(x - 3, y + h + 2 - d, d, d, 90, 90); p.CloseFigure();
                using (SolidBrush b = new SolidBrush(Color.FromArgb(60, s.Col))) g.FillPath(b, p);
            }
            using (Pen u = new Pen(s.Col, 2.5f)) { u.StartCap = u.EndCap = LineCap.Round; g.DrawLine(u, x - 2, y + h + 3, x + w + 2, y + h + 3); }
            return;
        }
        int n = s.Pts.Length;
        float upto = k * (n - 1);
        int whole = (int)upto;
        List<PointF> pts = new List<PointF>();
        for (int i = 0; i <= whole && i < n; i++) pts.Add(s.Pts[i]);
        if (whole + 1 < n) {
            float f = upto - whole; PointF a = s.Pts[whole], b = s.Pts[whole + 1];
            pts.Add(new PointF(a.X + (b.X - a.X) * f, a.Y + (b.Y - a.Y) * f));
        }
        if (pts.Count < 2) return;
        PointF[] arr = pts.ToArray();
        using (Pen glow = new Pen(Color.FromArgb(70, s.Col), s.Width + 7))
        using (Pen pen = new Pen(s.Col, s.Width)) {
            glow.StartCap = glow.EndCap = pen.StartCap = pen.EndCap = LineCap.Round;
            glow.LineJoin = pen.LineJoin = LineJoin.Round;
            g.DrawLines(glow, arr);
            g.DrawLines(pen, arr);
            if (s.Kind == "arrow" && k > 0.8f) {
                PointF tip = s.Pts[n - 1], back = s.Pts[Math.Max(0, n - 4)];
                double ang = Math.Atan2(tip.Y - back.Y, tip.X - back.X);
                float len = (8 + s.Width * 3) * Math.Min(1, (k - 0.8f) / 0.2f);
                for (int sgn = -1; sgn <= 1; sgn += 2) {
                    double a = ang + Math.PI + sgn * 0.5;
                    PointF end = new PointF(tip.X + len * (float)Math.Cos(a), tip.Y + len * (float)Math.Sin(a));
                    g.DrawLine(glow, tip, end); g.DrawLine(pen, tip, end);
                }
            }
        }
    }

    static void DrawLabel(Graphics g, SketchShape s, float k) {
        using (Font f = new Font("Segoe UI Semibold", 12f)) {
            SizeF sz = g.MeasureString(s.Text, f);
            float pad = 10, x = s.Pts[0].X, y = s.Pts[0].Y - 8 * (1 - k);
            RectangleF r = new RectangleF(x, y, sz.Width + pad * 2, sz.Height + pad);
            int a = (int)(255 * k);
            using (GraphicsPath p = new GraphicsPath()) {
                float d = r.Height;
                p.AddArc(r.X, r.Y, d, d, 90, 180); p.AddArc(r.Right - d, r.Y, d, d, 270, 180); p.CloseFigure();
                using (SolidBrush bg = new SolidBrush(Color.FromArgb((int)(235 * k), 31, 30, 29))) g.FillPath(bg, p);
                using (Pen edge = new Pen(Color.FromArgb(a, s.Col), 1.5f)) g.DrawPath(edge, p);
            }
            using (SolidBrush fg = new SolidBrush(Color.FromArgb(a, 245, 244, 238)))
                g.DrawString(s.Text, f, fg, x + pad, y + pad / 2);
        }
    }

    // ---- push the frame to the screen with per-pixel transparency ----
    [StructLayout(LayoutKind.Sequential)] struct PT { public int x, y; }
    [StructLayout(LayoutKind.Sequential)] struct SZ { public int cx, cy; }
    [StructLayout(LayoutKind.Sequential, Pack = 1)] struct BLEND { public byte op, flags, alpha, format; }
    [StructLayout(LayoutKind.Sequential)] struct BIH { public int size, width, height; public short planes, bits; public int compression, imageSize, xppm, yppm, used, important; }
    [DllImport("user32.dll")] static extern bool UpdateLayeredWindow(IntPtr h, IntPtr dst, ref PT pt, ref SZ sz, IntPtr src, ref PT srcPt, int key, ref BLEND b, int flags);
    [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr h);
    [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr h, IntPtr dc);
    [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleDC(IntPtr dc);
    [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr dc);
    [DllImport("gdi32.dll")] static extern IntPtr SelectObject(IntPtr dc, IntPtr o);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr o);
    [DllImport("gdi32.dll")] static extern IntPtr CreateDIBSection(IntPtr dc, ref BIH bmi, uint usage, out IntPtr bits, IntPtr section, uint offset);

    void Push(Bitmap bmp, double alpha) {
        int w = bmp.Width, h = bmp.Height;
        System.Drawing.Imaging.BitmapData data = bmp.LockBits(new Rectangle(0, 0, w, h),
            System.Drawing.Imaging.ImageLockMode.ReadOnly, System.Drawing.Imaging.PixelFormat.Format32bppPArgb);
        IntPtr screen = GetDC(IntPtr.Zero), mem = CreateCompatibleDC(screen), bits;
        BIH bih = new BIH { size = 40, width = w, height = -h, planes = 1, bits = 32 };
        IntPtr dib = CreateDIBSection(screen, ref bih, 0, out bits, IntPtr.Zero, 0);
        byte[] row = new byte[w * 4];
        for (int y = 0; y < h; y++) {
            Marshal.Copy(new IntPtr(data.Scan0.ToInt64() + (long)y * data.Stride), row, 0, row.Length);
            Marshal.Copy(row, 0, new IntPtr(bits.ToInt64() + (long)y * w * 4), row.Length);
        }
        bmp.UnlockBits(data);
        IntPtr old = SelectObject(mem, dib);
        try {
            PT dst = new PT { x = Left, y = Top }, src = new PT();
            SZ sz = new SZ { cx = w, cy = h };
            BLEND bl = new BLEND { op = 0, flags = 0, alpha = (byte)Math.Max(0, Math.Min(255, alpha * 255)), format = 1 };
            UpdateLayeredWindow(Handle, screen, ref dst, ref sz, mem, ref src, 0, ref bl, 2);
        } finally {
            SelectObject(mem, old); DeleteObject(dib); DeleteDC(mem); ReleaseDC(IntPtr.Zero, screen);
        }
    }
}
"@

function Get-Color($hex) {
    if ($hex) { return [System.Drawing.ColorTranslator]::FromHtml($hex) }
    [System.Drawing.Color]::FromArgb(217, 119, 87)   # Claude orange
}

$items = @((Get-Content $File -Raw | ConvertFrom-Json) | ForEach-Object { $_ })   # unroll the JSON array
if ($File -like "*claude-sketch-*.json") { Remove-Item $File -ErrorAction SilentlyContinue }

$shapes = New-Object 'System.Collections.Generic.List[SketchShape]'
foreach ($it in $items) {
    $s = New-Object SketchShape
    $s.Col = Get-Color $it.color
    $s.Width = if ($it.width) { [float]$it.width } else { 4 }
    $s.Kind = 'stroke'
    switch ($it.type) {
        'circle' {
            $rx = if ($it.rx) { $it.rx } elseif ($it.r) { $it.r } else { 40 }
            $ry = if ($it.ry) { $it.ry } elseif ($it.r) { $it.r } else { $rx }
            $s.Pts = [Sketch]::Ellipse($it.at[0], $it.at[1], $rx, $ry)
        }
        'arrow' { $s.Kind = 'arrow'; $s.Pts = [Sketch]::Line($it.from[0], $it.from[1], $it.to[0], $it.to[1]) }
        'line'  { $s.Pts = [Sketch]::Line($it.from[0], $it.from[1], $it.to[0], $it.to[1]) }
        'rect'  { $s.Pts = [Sketch]::Rect($it.x, $it.y, $it.w, $it.h) }
        'path'  { $s.Pts = [Sketch]::Path([float[]]@($it.points | ForEach-Object { $_[0]; $_[1] })) }
        'text'  { $s.Kind = 'text'; $s.Text = [string]$it.text; $s.Pts = @([System.Drawing.PointF]::new($it.at[0], $it.at[1])) }
        'point' { $s.Kind = 'point'; if ($it.label) { $s.Text = [string]$it.label }; $s.Pts = @([System.Drawing.PointF]::new($it.at[0], $it.at[1])) }
        'highlight' { $s.Kind = 'highlight'; $s.Pts = @([System.Drawing.PointF]::new($it.x, $it.y), [System.Drawing.PointF]::new($it.w, $it.h)) }
        default { continue }
    }
    $shapes.Add($s)
}

[Sketch]::Start = [System.Drawing.PointF]::new($cur.X, $cur.Y)
$form = New-Object Sketch($shapes, $Seconds)
[System.Windows.Forms.Application]::Run($form)
Remove-Item $pidFile -ErrorAction SilentlyContinue
