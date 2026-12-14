"""Media references of the OTIO exporter used before Resolve 18.5."""
import os

import opentimelineio as otio

from ayon_resolve.otio import davinci_export


class FakeMediaPoolItem:
    def __init__(self, path):
        self.path = path

    def GetName(self):
        return os.path.basename(self.path)

    def GetMetadata(self):
        return {}

    def GetClipProperty(self, name=None):
        properties = {
            "File Path": self.path,
            "FPS": "25",
            "Type": "Video",
            "Start": "1001",
            "Frames": "48",
            "Start TC": "00:00:40:01",
        }
        if name is None:
            return properties
        return properties[name]


def test_image_sequence(tmp_path):
    path = str(tmp_path / "plate.[1001-1048].exr")

    reference = davinci_export.create_otio_reference(FakeMediaPoolItem(path))

    assert isinstance(reference, otio.schema.ImageSequenceReference)
    assert reference.name_prefix == "plate."
    assert reference.frame_zero_padding == 4


def test_movie_with_frame_range_in_its_name(tmp_path):
    movie = tmp_path / "movie.[1001-1048].mp4"
    movie.write_bytes(b"")

    reference = davinci_export.create_otio_reference(
        FakeMediaPoolItem(str(movie))
    )

    assert isinstance(reference, otio.schema.ExternalReference)
    assert reference.target_url == str(movie)
