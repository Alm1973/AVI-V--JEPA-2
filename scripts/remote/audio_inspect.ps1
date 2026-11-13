# Read-only: where Windows and V would send and take sound. Changes nothing.
#   audio_inspect.ps1
# Prints: the default device for each role (console, multimedia, communications) for
# playback and recording; every audio endpoint in any state with its volume and mute;
# the ReSpeaker Lite's USB interfaces; V's startup task command lines; AVI_* variables;
# V's dashboard settings keys that touch sound; the deployed hearing/voice files' hashes.
$ErrorActionPreference = "Stop"
Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace VAudioRO2 {
  [StructLayout(LayoutKind.Sequential)] public struct PROPERTYKEY { public Guid fmtid; public uint pid; }
  [StructLayout(LayoutKind.Explicit, Size = 24)] public struct PROPVARIANT {
    [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr p; }

  [ComImport, Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IPropertyStore {
    int GetCount(out uint n); int GetAt(uint i, out PROPERTYKEY k);
    int GetValue(ref PROPERTYKEY k, out PROPVARIANT v); }

  [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDevice {
    int Activate(ref Guid iid, int ctx, IntPtr p, [MarshalAs(UnmanagedType.IUnknown)] out object o);
    int OpenPropertyStore(int access, out IPropertyStore s);
    int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id); int GetState(out int state); }

  [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceCollection { int GetCount(out uint n); int Item(uint i, out IMMDevice d); }

  [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceEnumerator {
    int EnumAudioEndpoints(int flow, int mask, out IMMDeviceCollection c);
    int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice d); }

  [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }

  [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioEndpointVolume {
    int RegisterControlChangeNotify(IntPtr p); int UnregisterControlChangeNotify(IntPtr p);
    int GetChannelCount(out uint n);
    int SetMasterVolumeLevel(float db, ref Guid ctx); int SetMasterVolumeLevelScalar(float v, ref Guid ctx);
    int GetMasterVolumeLevel(out float db); int GetMasterVolumeLevelScalar(out float v);
    int SetChannelVolumeLevel(uint c, float db, ref Guid ctx); int SetChannelVolumeLevelScalar(uint c, float v, ref Guid ctx);
    int GetChannelVolumeLevel(uint c, out float db); int GetChannelVolumeLevelScalar(uint c, out float v);
    int SetMute([MarshalAs(UnmanagedType.Bool)] bool m, ref Guid ctx);
    int GetMute([MarshalAs(UnmanagedType.Bool)] out bool m); }

  public static class Look {
    static PROPERTYKEY NameKey = new PROPERTYKEY { fmtid = new Guid("a45c254e-df1c-4efd-8020-67d146a850e0"), pid = 14 };
    static string Name(IMMDevice d) {
      try {
        IPropertyStore ps; d.OpenPropertyStore(0, out ps);
        PROPVARIANT v; ps.GetValue(ref NameKey, out v);
        return v.vt == 31 ? Marshal.PtrToStringUni(v.p) : "?";
      } catch (Exception e) { return "(name not readable: " + e.GetType().Name + ")"; } }
    static string State(int s) {
      return s == 1 ? "active" : s == 2 ? "disabled" : s == 4 ? "not present" : s == 8 ? "unplugged" : s.ToString(); }
    static string Level(IMMDevice d) {
      try {
        var iid = new Guid("5CDF2C82-841E-4546-9722-0CF74078229A"); object o;
        if (d.Activate(ref iid, 23, IntPtr.Zero, out o) != 0) return "";
        var v = (IAudioEndpointVolume)o; float s; bool m;
        v.GetMasterVolumeLevelScalar(out s); v.GetMute(out m);
        return string.Format("volume {0:F2}, muted {1}", s, m ? 1 : 0);
      } catch { return ""; } }
    public static List<string> All() {
      var outp = new List<string>();
      var en = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
      string[] flows = { "playback", "recording" }; string[] roles = { "console", "multimedia", "communications" };
      for (int f = 0; f < 2; f++)
        for (int r = 0; r < 3; r++) {
          string got;
          try { IMMDevice d; en.GetDefaultAudioEndpoint(f, r, out d); got = Name(d); }
          catch { got = "(none)"; }
          outp.Add(string.Format("default {0} ({1}): {2}", flows[f], roles[r], got)); }
      for (int f = 0; f < 2; f++) {
        IMMDeviceCollection col; en.EnumAudioEndpoints(f, 15, out col);
        uint n; col.GetCount(out n);
        for (uint i = 0; i < n; i++) {
          try {
            IMMDevice d; col.Item(i, out d); int s; d.GetState(out s);
            outp.Add(string.Format("{0} | {1} | {2} | {3}", flows[f], Name(d), State(s), s == 1 ? Level(d) : ""));
          } catch (Exception e) { outp.Add(flows[f] + " | (one endpoint not readable: " + e.GetType().Name + ")"); } } }
      return outp; }
  }
}
"@
"== Windows audio"
[VAudioRO2.Look]::All()
"== ReSpeaker Lite USB interfaces"
Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match "VID_2886&PID_0019" } |
  ForEach-Object { "{0} | {1} | {2} | {3}" -f $_.Class, $_.FriendlyName, $_.Status, ($_.InstanceId -replace "^.*?(MI_\d\d)?(\\.*)?$", '$1') }
"== V's startup tasks"
foreach ($t in "AVI dashboard", "AVI watchdog", "AVI mind") {
  $task = Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
  if ($task) { foreach ($a in $task.Actions) { "{0} | {1} {2}" -f $t, ($a.Execute -replace [regex]::Escape($env:USERPROFILE), "~"), ($a.Arguments -replace [regex]::Escape($env:USERPROFILE), "~") } }
  else { "$t | (no such task)" } }
"== AVI_* and V_* variables (user, machine)"
foreach ($scope in "User", "Machine") {
  [Environment]::GetEnvironmentVariables($scope).Keys | Where-Object { $_ -match "^(AVI|V)_" } |
    ForEach-Object { "{0} | {1}" -f $scope, $_ } }
"== V's dashboard settings, keys about sound"
$sp = Join-Path $env:USERPROFILE "avi-remote\dashboard-settings.json"
if (Test-Path $sp) {
  $j = Get-Content $sp -Raw | ConvertFrom-Json
  $j.PSObject.Properties | Where-Object { $_.Name -match "voice|speak|speech|sound|mic|audio|quiet|hear|volume" } |
    ForEach-Object { "{0} = {1}" -f $_.Name, ($_.Value | ConvertTo-Json -Compress -Depth 3) } }
else { "(no settings file)" }
"== deployed files"
foreach ($f in "avi_bot\hearing\listener.py", "avi_bot\hearing\ear.py", "avi_bot\voice\output.py") {
  $p = Join-Path $env:USERPROFILE "avi\$f"
  "{0} | {1}" -f $f, (Get-FileHash $p -Algorithm SHA256).Hash.Substring(0, 16).ToLower() }
Select-String -Path (Join-Path $env:USERPROFILE "avi\avi_bot\hearing\listener.py") -Pattern "^(PATH_S|ECHO_TAIL_S|MIN_TAIL_S) =" |
  ForEach-Object { "listener: " + ($_.Line -replace "\s+#.*$", "") }
Select-String -Path (Join-Path $env:USERPROFILE "avi\avi_bot\hearing\ear.py") -Pattern "^(MICS|SPEAKERS) =" | ForEach-Object { "ear: " + $_.Line }
"== V running?"
"off switch: $(Test-Path (Join-Path $env:USERPROFILE 'avi-remote\v-off.json'))"
"python processes: $(@(Get-CimInstance Win32_Process -Filter "Name='python.exe'").Count)"
