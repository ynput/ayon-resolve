# Test media

The media the tests import into Resolve, small and in formats Resolve
reads on Windows, macOS and Linux. The `make_media` fixture copies them
under the file name each test needs (`my plate (v2).mov`,
`plate.%04d.png`, ...), so the tests need no tool to make media.

- `clip.mov`: ProRes 422 Proxy, 128x72, 24 frames at 24 fps, no audio.
- `sequence/frame.1001.png` to `frame.1012.png`: PNG, 128x72.

They were made once with ffmpeg's test pattern; to remake them:

```shell
ffmpeg -f lavfi -i testsrc=size=128x72:rate=24 -frames:v 24 -an \
    -c:v prores_ks -profile:v 0 -pix_fmt yuv422p10le \
    -fflags +bitexact -flags:v +bitexact clip.mov
ffmpeg -f lavfi -i testsrc=size=128x72:rate=24 -frames:v 12 \
    -start_number 1001 -fflags +bitexact -flags:v +bitexact \
    sequence/frame.%04d.png
```

A sequence with other frames needs `FIRST_FRAME` and `LAST_FRAME` in
`conftest.py` changed to match.
