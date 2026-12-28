using System;
using System.Runtime.InteropServices;
using System.Text;

public static class PetScreen
{
    [StructLayout(LayoutKind.Sequential)]
    public struct Rect
    {
        public int Left, Top, Right, Bottom;
        public int Width { get { return Right - Left; } }
        public int Height { get { return Bottom - Top; } }
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct ScreenPoint
    {
        public int X, Y;

        public ScreenPoint(int x, int y) { X = x; Y = y; }
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct MonitorInfo
    {
        public int Size;
        public Rect Bounds, WorkArea;
        public uint Flags;
    }

    [DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetClassName(IntPtr window, StringBuilder name, int capacity);

    [DllImport("user32.dll")]
    private static extern bool IsIconic(IntPtr window);

    [DllImport("user32.dll")]
    private static extern bool IsZoomed(IntPtr window);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowLong(IntPtr window, int index);

    [DllImport("user32.dll")]
    private static extern IntPtr MonitorFromWindow(IntPtr window, uint flags);

    [DllImport("user32.dll")]
    private static extern IntPtr MonitorFromPoint(ScreenPoint point, uint flags);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfo info);

    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr window, out Rect bounds);

    [DllImport("user32.dll")]
    private static extern bool GetPhysicalCursorPos(out ScreenPoint point);

    [DllImport("user32.dll")]
    private static extern bool SetWindowPos(IntPtr window, IntPtr insertAfter, int x, int y, int width, int height, uint flags);

    [DllImport("user32.dll")]
    private static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);

    [DllImport("dwmapi.dll")]
    private static extern int DwmGetWindowAttribute(IntPtr window, int attribute, out Rect value, int size);

    public static ScreenPoint Cursor()
    {
        ScreenPoint point;
        GetPhysicalCursorPos(out point);
        return point;
    }

    public static Rect WindowBounds(IntPtr window)
    {
        IntPtr prior = SetThreadDpiAwarenessContext(new IntPtr(-4));
        try
        {
            Rect bounds;
            GetWindowRect(window, out bounds);
            return bounds;
        }
        finally { RestoreDpi(prior); }
    }

    public static Rect WorkArea(int x, int y)
    {
        IntPtr prior = SetThreadDpiAwarenessContext(new IntPtr(-4));
        try
        {
            var info = new MonitorInfo { Size = Marshal.SizeOf(typeof(MonitorInfo)) };
            GetMonitorInfo(MonitorFromPoint(new ScreenPoint(x, y), 2), ref info);
            return info.WorkArea;
        }
        finally { RestoreDpi(prior); }
    }

    public static void Move(IntPtr window, int x, int y)
    {
        IntPtr prior = SetThreadDpiAwarenessContext(new IntPtr(-4));
        try
        {
            const uint noSizeNoZOrderNoActivate = 0x0015;
            SetWindowPos(window, IntPtr.Zero, x, y, 0, 0, noSizeNoZOrderNoActivate);
        }
        finally { RestoreDpi(prior); }
    }

    private static void RestoreDpi(IntPtr prior)
    {
        if (prior != IntPtr.Zero) SetThreadDpiAwarenessContext(prior);
    }

    public static bool IsFullscreenActive(uint petProcessId)
    {
        IntPtr window = GetForegroundWindow();
        if (window == IntPtr.Zero || IsIconic(window)) return false;

        uint processId;
        GetWindowThreadProcessId(window, out processId);
        if (processId == petProcessId) return false;

        var name = new StringBuilder(64);
        GetClassName(window, name, name.Capacity);
        switch (name.ToString())
        {
            case "Progman":
            case "WorkerW":
            case "Shell_TrayWnd":
            case "Shell_SecondaryTrayWnd":
                return false;
        }

        const int windowStyle = -16;
        const int caption = 0x00C00000;
        if (IsZoomed(window) && (GetWindowLong(window, windowStyle) & caption) == caption) return false;

        // Compare the visible frame and monitor in physical pixels on mixed-DPI desktops.
        IntPtr priorDpi = SetThreadDpiAwarenessContext(new IntPtr(-4));
        try
        {
            const uint nearestMonitor = 2;
            var info = new MonitorInfo { Size = Marshal.SizeOf(typeof(MonitorInfo)) };
            if (!GetMonitorInfo(MonitorFromWindow(window, nearestMonitor), ref info)) return false;

            const int extendedFrameBounds = 9;
            Rect bounds;
            if (DwmGetWindowAttribute(window, extendedFrameBounds, out bounds, Marshal.SizeOf(typeof(Rect))) != 0 &&
                !GetWindowRect(window, out bounds)) return false;

            const int tolerance = 2;
            return bounds.Left <= info.Bounds.Left + tolerance &&
                   bounds.Top <= info.Bounds.Top + tolerance &&
                   bounds.Right >= info.Bounds.Right - tolerance &&
                   bounds.Bottom >= info.Bounds.Bottom - tolerance;
        }
        finally { RestoreDpi(priorDpi); }
    }
}
