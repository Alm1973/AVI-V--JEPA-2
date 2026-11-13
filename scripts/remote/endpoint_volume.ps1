# Read, or set, the volume of one playback device by name. Windows Core Audio, no
# extra packages.
#   endpoint_volume.ps1 get                       every active playback device: name|volume|muted
#   endpoint_volume.ps1 set "<name part>" 0.6 0   set volume (0-1) and mute (0/1) on the ONE
#                                                 device whose name contains <name part>
# "set" refuses unless exactly one device matches. It prints what the device was
# before and what it is after, so a caller can put it back.
param([string]$Action = "get", [string]$Match = "", [double]$Value = -1, [int]$Mute = -1)
$ErrorActionPreference = "Stop"
Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace VAudio {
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
  interface IMMDeviceEnumerator { int EnumAudioEndpoints(int flow, int mask, out IMMDeviceCollection c); }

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

  public class Endpoint {
    public string Name; public float Volume; public bool Muted; internal IAudioEndpointVolume Vol;
    public void Set(float v, bool mute) {
      Guid ctx = Guid.Empty;
      Marshal.ThrowExceptionForHR(Vol.SetMasterVolumeLevelScalar(v, ref ctx));
      Marshal.ThrowExceptionForHR(Vol.SetMute(mute, ref ctx));
      Marshal.ThrowExceptionForHR(Vol.GetMasterVolumeLevelScalar(out Volume));
      Marshal.ThrowExceptionForHR(Vol.GetMute(out Muted)); }
  }

  public static class Audio {
    public static List<Endpoint> Playback() {
      var list = new List<Endpoint>();
      var en = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
      IMMDeviceCollection col;
      Marshal.ThrowExceptionForHR(en.EnumAudioEndpoints(0, 1, out col));    // render, active
      uint n; col.GetCount(out n);
      var key = new PROPERTYKEY { fmtid = new Guid("a45c254e-df1c-4efd-8020-67d146a850e0"), pid = 14 };
      var iid = new Guid("5CDF2C82-841E-4546-9722-0CF74078229A");
      for (uint i = 0; i < n; i++) {
        IMMDevice d; col.Item(i, out d);
        IPropertyStore ps; Marshal.ThrowExceptionForHR(d.OpenPropertyStore(0, out ps));
        PROPVARIANT v; ps.GetValue(ref key, out v);
        object o; Marshal.ThrowExceptionForHR(d.Activate(ref iid, 23, IntPtr.Zero, out o));
        var e = new Endpoint { Name = v.vt == 31 ? Marshal.PtrToStringUni(v.p) : "?", Vol = (IAudioEndpointVolume)o };
        e.Vol.GetMasterVolumeLevelScalar(out e.Volume); e.Vol.GetMute(out e.Muted);
        list.Add(e);
      }
      return list;
    }
  }
}
"@
$all = [VAudio.Audio]::Playback()
if ($Action -eq "get") {
  foreach ($e in $all) { "{0}|{1:F3}|{2}" -f $e.Name, $e.Volume, [int]$e.Muted }
  exit 0
}
$hit = @($all | Where-Object { $_.Name.ToLower().Contains($Match.ToLower()) })
if ($Match -eq "" -or $hit.Count -ne 1 -or $Value -lt 0 -or $Value -gt 1 -or $Mute -lt 0) {
  "REFUSED: {0} devices match '{1}' (need exactly 1), value {2}, mute {3}" -f $hit.Count, $Match, $Value, $Mute
  exit 2
}
$e = $hit[0]
"before|{0}|{1:F3}|{2}" -f $e.Name, $e.Volume, [int]$e.Muted
$e.Set([float]$Value, [bool]$Mute)
"after|{0}|{1:F3}|{2}" -f $e.Name, $e.Volume, [int]$e.Muted
