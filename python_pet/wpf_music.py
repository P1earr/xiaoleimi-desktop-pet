"""Playback of the approved 48-frame headphone loop."""
from System import Array, Byte, Uri
from System.Windows import Int32Rect
from System.Windows.Media import ScaleTransform, PixelFormats
from System.Windows.Media.Imaging import (BitmapCacheOption, BitmapCreateOptions, BitmapDecoder,
                                         BitmapSource, CroppedBitmap, FormatConvertedBitmap)


def idle_palette(sheet):
    # Map the measured ink and pink midtones to the idle sprite in straight
    # BGRA space. Keep alpha and the pale cream highlights intact.
    curves = (
        [(0, 0), (75, 74), (196, 194), (219, 219), (255, 255)],
        [(0, 0), (36, 26), (190, 184), (235, 235), (255, 255)],
        [(0, 0), (29, 18), (190, 187), (251, 249), (255, 255)],
    )
    width, height = sheet.PixelWidth, sheet.PixelHeight
    stride = width * 4
    pixels = Array.CreateInstance(Byte, stride * height)
    FormatConvertedBitmap(sheet, PixelFormats.Bgra32, None, 0).CopyPixels(pixels, stride, 0)
    data = bytearray(bytes(pixels))
    for channel, points in enumerate(curves):
        table = bytearray(range(256))
        for (x, y), (end, target) in zip(points, points[1:]):
            for i in range(x, end):
                table[i] = round(y + (target-y)*(i-x)/(end-x))
        data[channel::4] = data[channel::4].translate(table)
    memoryview(pixels).cast('B')[:] = data
    result = BitmapSource.Create(width, height, 96., 96., PixelFormats.Bgra32, None, pixels, stride)
    result.Freeze()
    return result


class Listening:
    def __init__(self):
        self.started = None
        # The square tiles include transparent space for notes around the pet.
        self.scale = ScaleTransform(1.16, 1.16, 52, 52)

    def pose(self, now):
        if self.started is None:
            self.started = now
        return -2, int((now - self.started) * 25) % 48

    def load(self, path, frames):
        sheet = BitmapDecoder.Create(Uri(str(path)), getattr(BitmapCreateOptions, "None"),
                                     BitmapCacheOption.OnLoad).Frames[0]
        sheet = idle_palette(sheet)
        for i in range(48):
            tile = CroppedBitmap(sheet, Int32Rect(i % 8 * 288, i // 8 * 288, 288, 288))
            tile.Freeze()
            frames[-2, i] = tile
