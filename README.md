# photo_selector

A small, fast, dark-mode desktop app for going through a folder of photos and picking the ones you want. Selected photos are copied to a separate folder. Your originals are never changed.

## Features

- **Selection tab:** view one photo at a time and move with the arrow keys or on-screen arrows. **Select** (blue) copies the photo and turns into **Selected** (green). **Remove** (red) deletes that copy.
- **All photos tab:** a thumbnail grid with each file name and its Selected / Not selected status. Click a thumbnail to open it. The total number of selected photos is shown at the top right; click it to view them.
- **Selected tab:** view only the selected photos, one at a time. The one action here is **Remove**.
- **Settings tab:** choose the photo folder and the selected photos folder. The choice is remembered.
- `selected_images.txt` in the selected photos folder lists the names of the images there and is kept up to date.
- Selections are read from the selected photos folder, so they are still shown after restarting the app.

## Requirements

- Windows
- Python 3 (with Tkinter, included in the standard installer)
- [Pillow](https://pypi.org/project/pillow/)

```powershell
pip install pillow
```

## Run

Double-click `Photo Selector.bat`, or run:

```powershell
pythonw photo_selector.pyw
```

On first use, open the **Settings** tab, choose your two folders and press **Save**.

## Keyboard shortcuts

| Key | Action |
| --- | --- |
| Left / Right | Previous / next photo |
| Up / Down | Move between rows in the grid |
| Home / End | First / last photo |
| Space | Select |
| Enter | Select, or open the highlighted photo from the grid |
| Delete | Remove the selected copy (Selection and Selected tabs) |

## Notes

- **Remove** deletes the copy permanently (it does not go to the Recycle Bin).
- A photo counts as selected when a file with the same name is in the selected photos folder.
- Supported formats: JPG, PNG, BMP, GIF, WebP and TIFF.
