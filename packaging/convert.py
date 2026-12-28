"""Convert the supplied WebP atlas to a portable PNG and Windows icon."""
from pathlib import Path
import os
import struct
from python_pet.wpf import load_wpf, sta

def convert():
    from System import Uri
    from System.IO import MemoryStream
    from System.Windows import Int32Rect
    from System.Windows.Media.Imaging import BitmapFrame, BitmapImage, CroppedBitmap, PngBitmapEncoder
    home = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
    sheet = BitmapImage(Uri(str(home/"pets/xiaolemi/spritesheet.webp")))
    def png(image):
        encoder = PngBitmapEncoder()
        encoder.Frames.Add(BitmapFrame.Create(image))
        stream = MemoryStream()
        encoder.Save(stream)
        return bytes(stream.ToArray())
    dest = Path(".build/app/assets")
    (dest/"spritesheet.png").write_bytes(png(sheet))
    icon = png(CroppedBitmap(sheet,Int32Rect(0,0,192,208)))
    (dest/"leimi.ico").write_bytes(struct.pack("<HHHBBBBHHII",0,1,1,192,208,0,0,1,32,len(icon),22)+icon)

load_wpf()
sta(convert)
