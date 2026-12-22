"""Runtime camera mode changes leave camera selection policy intact."""

from cavia.vision.camera_source import CameraSettings, CameraSource


def test_camera_modes_cycle_in_order():
    source = CameraSource(CameraSettings(mode="auto", ip="192.0.2.1"))

    assert [source.cycle_mode() for _ in range(4)] == ["xiao", "laptop", "auto", "xiao"]


def test_camera_mode_cycle_skips_unconfigured_xiao():
    source = CameraSource(CameraSettings(mode="laptop"))

    assert [source.cycle_mode() for _ in range(3)] == ["auto", "laptop", "auto"]
