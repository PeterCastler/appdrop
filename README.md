# AppDrop

AppDrop adds AppImages to your Linux application menu. Drop in an `.AppImage`, review the suggested name and category, then click **Install** and **Done**.

## Run AppDrop

AppDrop uses Python 3, PyGObject, and GTK 4.10 or later. It was tested on CachyOS with KDE Plasma. Bubblewrap (`bwrap`) is optional and enables AppDrop to read the embedded launcher from supported AppImages in an isolated environment.

```sh
git clone https://github.com/PeterCastler/appdrop.git
cd appdrop
./appimage-installer.py
```

To open AppDrop itself from your application menu, run `./appimage-installer.py --add-to-menu`. Its launcher points to the script in your checkout, so keep the checkout where it is.

## What installation does

AppDrop uses the embedded name and category when it can read them. Both fields are editable. If AppDrop cannot read the name, it suggests one from the filename. If it cannot find a supported category, it prompts you to choose one.

AppDrop copies the executable to `~/Applications/` and adds a `.desktop` launcher under `${XDG_DATA_HOME:-$HOME/.local/share}/applications/`. It leaves the original download intact. To remove an app, delete its installed copy and the corresponding `local.appimage.*.desktop` file.
