$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\pythonw.exe'
$icon = Join-Path $project 'ai_boardroom\assets\ai-boardroom.ico'
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
if (-not (Test-Path -LiteralPath $python -PathType Leaf) -or
    -not (Test-Path -LiteralPath $icon -PathType Leaf) -or
    -not $desktop -or -not (Test-Path -LiteralPath $desktop -PathType Container)) {
    throw 'AI-Boardroom kisayolu icin .venv, simge ve masaustu klasoru gerekli.'
}

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

public static class BoardroomShortcut
{
    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PropertyKey
    {
        public Guid Format;
        public uint Id;
    }

    [StructLayout(LayoutKind.Explicit, Size = 24)]
    struct PropVariant
    {
        [FieldOffset(0)] public ushort Type;
        [FieldOffset(8)] public IntPtr Value;
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore
    {
        void GetCount(out uint count);
        void GetAt(uint index, out PropertyKey key);
        void GetValue(ref PropertyKey key, out PropVariant value);
        void SetValue(ref PropertyKey key, ref PropVariant value);
        void Commit();
    }

    public static void SetAppId(string path, string appId)
    {
        Guid shellLink = new Guid("00021401-0000-0000-C000-000000000046");
        object link = Activator.CreateInstance(Type.GetTypeFromCLSID(shellLink));
        try
        {
            var file = (IPersistFile)link;
            file.Load(path, 2); // STGM_READWRITE
            var properties = (IPropertyStore)link;
            var key = new PropertyKey { Format = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), Id = 5 };
            // VT_LPWSTR is the shell property type for System.AppUserModel.ID.
            var value = new PropVariant { Type = 31, Value = Marshal.StringToCoTaskMemUni(appId) };
            try
            {
                properties.SetValue(ref key, ref value);
                properties.Commit();
                file.Save(path, true);
            }
            finally { Marshal.FreeCoTaskMem(value.Value); }
        }
        finally { Marshal.FinalReleaseComObject(link); }
    }
}
'@

$destination = Join-Path $desktop 'AI-Boardroom.lnk'
$pendingLink = Join-Path $desktop ('.ai-boardroom-' + [Guid]::NewGuid().ToString('N') + '.lnk')
try {
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($pendingLink)
    $shortcut.TargetPath = $python
    $shortcut.Arguments = '-E -X utf8 -m ai_boardroom'
    $shortcut.WorkingDirectory = $project
    $shortcut.IconLocation = "$icon,0"
    $shortcut.Description = 'AI-Boardroom'
    $shortcut.Save()
    [BoardroomShortcut]::SetAppId($pendingLink, 'FikrimVar.AIBoardroom')
    Move-Item -LiteralPath $pendingLink -Destination $destination -Force
} finally {
    if (Test-Path -LiteralPath $pendingLink) {
        Remove-Item -LiteralPath $pendingLink
    }
}
Write-Output $destination
