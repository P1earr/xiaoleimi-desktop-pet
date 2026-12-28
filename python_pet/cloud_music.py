"""Read only NetEase Cloud Music's Windows output sessions, never audio samples."""

from dataclasses import dataclass


def initialize_audio():
    import comtypes
    comtypes.CoInitialize()


def cloud_music_active():
    import comtypes
    import psutil
    from pycaw.api.audiopolicy import IAudioSessionControl2, IAudioSessionManager2
    from pycaw.api.endpointvolume import IAudioMeterInformation
    from pycaw.constants import DEVICE_STATE, EDataFlow
    from pycaw.utils import AudioUtilities

    devices = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(
        EDataFlow.eRender.value, DEVICE_STATE.ACTIVE.value)
    silent = None  # No active stream (paused/closed), distinct from a quiet passage.
    for i in range(devices.GetCount()):
        try:
            dev = devices.Item(i)
            raw = dev.Activate(IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None)
            manager = raw.QueryInterface(IAudioSessionManager2)
            sessions = manager.GetSessionEnumerator()
            for j in range(sessions.GetCount()):
                try:
                    session = sessions.GetSession(j).QueryInterface(IAudioSessionControl2)
                    pid = session.GetProcessId()
                    if not pid or psutil.Process(pid).name().lower() != "cloudmusic.exe":
                        continue
                    if session.GetState() != 1:
                        continue
                    silent = False
                    if session.QueryInterface(IAudioMeterInformation).GetPeakValue() > .00001:
                        return True
                except (psutil.Error, OSError, comtypes.COMError):
                    continue
        except (OSError, comtypes.COMError):
            continue  # Headphones may be unplugged during enumeration.
    return silent


@dataclass
class Playback:
    playing: bool = False
    hits: int = 0
    last_sound: float = 0

    def observe(self, audible, now):
        if audible:
            self.hits = self.hits + 1 if now - self.last_sound < 1.3 else 1
            self.last_sound = now
            self.playing = self.playing or self.hits >= 2
        elif audible is None or now - self.last_sound >= 2.5:
            self.hits = 0
            self.playing = False
