# Relay's shortcuts (.lnk) through the shell's Unicode interface (IShellLinkW), 14 Dec 2026.
# WScript.Shell keeps a shortcut's target, arguments and folders in the PC's ANSI code page. A path with letters outside
# it (a user name in Hindi or Chinese, a Python folder named that way) then throws "Value does not fall within the
# expected range" on save, or reads back with "?" in place of the letters. Every Relay shortcut is written and read here.
# Get-RelayLink returns an object with the same members WScript.Shell's shortcut has (TargetPath, Arguments,
# WorkingDirectory, Description, IconLocation as "file,index", WindowStyle, Save()), so callers did not change shape.
# If this PC cannot build the helper (Add-Type refused), it hands back WScript.Shell's shortcut: no worse than before.

$RelayLinkCode = @'
using System;
using System.Runtime.InteropServices;
using System.Text;
namespace RelayShell {
    [ComImport, Guid("000214F9-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IShellLinkW {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszFile, int cch, IntPtr pfd, uint fFlags);
        void GetIDList(out IntPtr ppidl);
        void SetIDList(IntPtr pidl);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszName, int cch);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string pszName);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszDir, int cch);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string pszDir);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszArgs, int cch);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string pszArgs);
        void GetHotkey(out short pwHotkey);
        void SetHotkey(short wHotkey);
        void GetShowCmd(out int piShowCmd);
        void SetShowCmd(int iShowCmd);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszIconPath, int cch, out int piIcon);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string pszIconPath, int iIcon);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string pszPathRel, uint dwReserved);
        void Resolve(IntPtr hwnd, uint fFlags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string pszFile);
    }
    [ComImport, Guid("0000010b-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPersistFile {
        void GetClassID(out Guid pClassID);
        [PreserveSig] int IsDirty();
        void Load([MarshalAs(UnmanagedType.LPWStr)] string pszFileName, uint dwMode);
        void Save([MarshalAs(UnmanagedType.LPWStr)] string pszFileName, [MarshalAs(UnmanagedType.Bool)] bool fRemember);
        void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string pszFileName);
        void GetCurFile([MarshalAs(UnmanagedType.LPWStr)] out string ppszFileName);
    }
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class CShellLink { }

    public class Link {
        public string FullName = "";
        public string TargetPath = "";
        public string Arguments = "";
        public string WorkingDirectory = "";
        public string Description = "";
        public string IconLocation = "";
        public int WindowStyle = 1;

        // Like WScript.Shell's CreateShortcut: an existing shortcut is read, a missing one starts empty.
        public static Link Open(string path) {
            Link l = new Link();
            l.FullName = path;
            if (!System.IO.File.Exists(path)) return l;
            object o = new CShellLink();
            try {
                ((IPersistFile)o).Load(path, 0);
                IShellLinkW s = (IShellLinkW)o;
                StringBuilder b = new StringBuilder(32768);
                s.GetPath(b, b.Capacity, IntPtr.Zero, 0); l.TargetPath = b.ToString();
                b = new StringBuilder(32768); s.GetArguments(b, b.Capacity); l.Arguments = b.ToString();
                b = new StringBuilder(32768); s.GetWorkingDirectory(b, b.Capacity); l.WorkingDirectory = b.ToString();
                b = new StringBuilder(32768); s.GetDescription(b, b.Capacity); l.Description = b.ToString();
                int idx;
                b = new StringBuilder(32768); s.GetIconLocation(b, b.Capacity, out idx);
                l.IconLocation = b.ToString() + "," + idx.ToString();
                int show; s.GetShowCmd(out show); l.WindowStyle = show;
            } finally { Marshal.ReleaseComObject(o); }
            return l;
        }

        // Like WScript.Shell: an existing shortcut is loaded first, so what Relay does not set (his shortcut key,
        // "Run as administrator") is kept when Refresh-Icons re-saves it.
        public void Save() {
            object o = new CShellLink();
            try {
                if (System.IO.File.Exists(FullName)) {
                    try { ((IPersistFile)o).Load(FullName, 0); } catch (Exception) { }
                }
                IShellLinkW s = (IShellLinkW)o;
                s.SetPath(TargetPath ?? "");
                s.SetArguments(Arguments ?? "");
                s.SetWorkingDirectory(WorkingDirectory ?? "");
                s.SetDescription(Description ?? "");
                string icon = IconLocation ?? "";
                int index = 0;
                int comma = icon.LastIndexOf(',');
                if (comma >= 0) {
                    int n;
                    if (Int32.TryParse(icon.Substring(comma + 1).Trim(), out n)) { index = n; icon = icon.Substring(0, comma); }
                }
                if (icon.Length > 0) s.SetIconLocation(icon, index);
                s.SetShowCmd(WindowStyle);
                ((IPersistFile)o).Save(FullName, true);
            } finally { Marshal.ReleaseComObject(o); }
        }
    }
}
'@

$RelayLinkFailed = $false     # Add-Type is tried once per process; after a failure every call uses WScript.Shell
function Get-RelayLink([string]$Path) {
    if (-not $script:RelayLinkFailed) {
        try {
            if (-not ('RelayShell.Link' -as [type])) { Add-Type -TypeDefinition $RelayLinkCode -ErrorAction Stop }
            return [RelayShell.Link]::Open($Path)
        } catch {
            if (-not ('RelayShell.Link' -as [type])) {
                $script:RelayLinkFailed = $true
                Write-Host ('  NOTE: the Unicode shortcut helper could not load (' + $_.Exception.Message + '); using the older way.') -ForegroundColor Yellow
            }
        }
    }
    return (New-Object -ComObject WScript.Shell).CreateShortcut($Path)
}
