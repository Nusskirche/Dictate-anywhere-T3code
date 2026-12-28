"""Records 16 kHz mono from the first microphone in T3's order that works."""
import logging

import numpy as np
import sounddevice as sd

RATE = 16000
log = logging.getLogger("write-anywhere")


def pick_devices(wanted, inputs, default):
    """Device indexes to try, best first. `inputs` maps index to name.

    T3 stores browser labels, which are the Windows name plus a suffix such as " (Bluetooth)".
    """
    order = []
    for label in [*wanted, "default"]:
        if label == "default":
            order.append(default)
        else:
            order += [i for i, name in inputs.items() if label.startswith(name)]
    return [i for i in dict.fromkeys(order) if i in inputs]


class Microphone:
    """Open, start and stop it from one thread: Windows audio is tied to the thread."""

    def __init__(self):
        self.stream = None
        self.name = ""
        self.level = 0.0
        self.blocks = []

    @property
    def hearing(self):
        """Bluetooth headsets take over half a second to send their first sound."""
        return bool(self.blocks)

    def start(self, wanted):
        sd._terminate()  # PortAudio only sees newly connected headsets after a restart
        sd._initialize()
        api_index, api = next((i, a) for i, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"])
        inputs = {i: d["name"] for i, d in enumerate(sd.query_devices())
                  if d["hostapi"] == api_index and d["max_input_channels"]}
        self.blocks, self.level = [], 0.0
        for index in pick_devices(wanted, inputs, api["default_input_device"]):
            stream = None
            try:
                stream = sd.InputStream(device=index, samplerate=RATE, channels=1, dtype="float32",
                                        callback=self._on_audio,
                                        extra_settings=sd.WasapiSettings(auto_convert=True))
                stream.start()
            except sd.PortAudioError as error:
                log.warning("Could not open %s: %s", inputs[index], error)
                if stream:
                    stream.close()
                continue
            self.stream, self.name = stream, inputs[index]
            return
        raise RuntimeError("No working microphone found")

    def _on_audio(self, data, frames, time, status):
        self.blocks.append(data[:, 0].copy())
        self.level = float(np.sqrt(np.mean(data ** 2)))

    def stop(self):
        if self.stream:
            try:
                self.stream.stop()
                self.stream.close()
            except sd.PortAudioError as error:  # a headset that disconnected; keep what was said
                log.warning("Closing %s: %s", self.name, error)
            self.stream = None
        self.level = 0.0
        blocks, self.blocks = self.blocks, []
        return np.concatenate(blocks) if blocks else np.zeros(0, np.float32)
