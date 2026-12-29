"""Create the Windows icon from the bundled atlas."""
from pathlib import Path
import struct
from python_pet.wpf import load_wpf, sta

def convert():
    from System import Uri
    from System.IO import MemoryStream
    from System.Windows import Int32Rect
    from System.Windows.Media.Imaging import BitmapFrame, BitmapImage, CroppedBitmap, PngBitmapEncoder
    dest = Path(".build/app/assets").resolve()
    sheet = BitmapImage(Uri(str(dest / "spritesheet.png")))
    def png(image):
        encoder = PngBitmapEncoder()
        encoder.Frames.Add(BitmapFrame.Create(image))
        stream = MemoryStream()
        encoder.Save(stream)
        return bytes(stream.ToArray())
    icon = png(CroppedBitmap(sheet,Int32Rect(0,0,192,208)))
    (dest/"leimi.ico").write_bytes(struct.pack("<HHHBBBBHHII",0,1,1,192,208,0,0,1,32,len(icon),22)+icon)

load_wpf()
sta(convert)
