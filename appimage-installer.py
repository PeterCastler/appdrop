#!/usr/bin/python3
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading

import gi

gi.require_versions({"Gdk": "4.0", "Gtk": "4.0"})
from gi.repository import Gdk, Gio, GLib, Gtk


APP_ID = "local.appimage.Installer"
APP_NAME = "AppDrop"
ENTRY = "Desktop Entry"
IMAGE_DIR = Path.home() / "Applications"
MENU_DIR = Path(GLib.get_user_data_dir()) / "applications"
CATEGORIES = (
    (None, "Choose a category"),
    ("AudioVideo", "Multimedia"),
    ("Development", "Development"),
    ("Education", "Education"),
    ("Game", "Games"),
    ("Graphics", "Graphics"),
    ("Network", "Internet"),
    ("Office", "Office"),
    ("Science", "Science"),
    ("Settings", "Settings"),
    ("System", "System"),
    ("Utility", "Utilities"),
    ("", "Other"),
)


def image_kind(path):
    with path.open("rb") as image:
        header = image.read(11)
    if path.suffix.lower() != ".appimage" or header[:4] != b"\x7fELF" or header[8:11] not in (
        b"AI\x01", b"AI\x02",
    ):
        raise ValueError("Choose a valid .AppImage file.")
    return header[10]


def embedded_entry(path, kind):
    # A type 2 runtime is executable code. Give it a private, size-limited
    # filesystem and no access to the user's files, session, or network.
    sandbox = shutil.which("bwrap")
    if kind != 2 or not sandbox:
        return None

    extract = """
        /image.AppImage --appimage-extract '*.desktop' >/dev/null 2>&1 || exit
        for file in squashfs-root/*.desktop; do
            test -f "$file" || continue
            exec /usr/bin/head -c 65536 -- "$file"
        done
    """
    try:
        with tempfile.TemporaryDirectory(dir=Path.home(), prefix=".appimage-preview-") as work:
            if not os.access(path, os.X_OK):
                copy = Path(work) / "image.AppImage"
                shutil.copyfile(path, copy)
                copy.chmod(0o700)
                path = copy
            data = subprocess.run(
                [
                    sandbox, "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent",
                    "--new-session", "--clearenv", "--proc", "/proc", "--dev", "/dev",
                    "--ro-bind", "/usr", "/usr",
                    "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
                    "--ro-bind", str(path), "/image.AppImage",
                    "--size", str(16 * 1024 * 1024), "--tmpfs", "/work", "--chdir", "/work",
                    "/usr/bin/sh", "-c", extract,
                ],
                check=True, timeout=5, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            ).stdout
        entry = GLib.KeyFile.new()
        entry.load_from_data(data.decode("utf-8"), len(data), GLib.KeyFileFlags.NONE)
        return entry
    except (OSError, ValueError, GLib.Error, subprocess.SubprocessError):
        return None


def inspect_image(path):
    if not path.is_file():
        raise ValueError("Choose a local .AppImage file.")
    kind = image_kind(path)
    stem = re.split(r"[-_. ]v?\d+(?:\.\d+)+", path.stem, maxsplit=1, flags=re.I)[0]
    name = re.sub(r"[-_]+", " ", stem).strip().title() or path.stem
    category = 0
    entry = embedded_entry(path, kind)
    if entry:
        try:
            embedded_name = entry.get_locale_string(ENTRY, "Name", None)
            name = " ".join(embedded_name.split()) or name
        except GLib.Error:
            pass
        try:
            categories = entry.get_string_list(ENTRY, "Categories")
            for value in categories:
                value = "AudioVideo" if value in ("Audio", "Video") else value
                category = next((i for i, (key, _) in enumerate(CATEGORIES) if key == value), 0)
                if category:
                    break
        except GLib.Error:
            pass
    return name, category


def launcher_data(name, executable, category, icon):
    quoted = re.sub(r'([\\"$`])', r"\\\1", str(executable)).replace("%", "%%")
    entry = GLib.KeyFile.new()
    entry.set_string(ENTRY, "Type", "Application")
    entry.set_string(ENTRY, "Name", name)
    entry.set_string(ENTRY, "Exec", f'"{quoted}"')
    entry.set_string(ENTRY, "Icon", icon)
    if category:
        entry.set_string_list(ENTRY, "Categories", [category])
    return entry.to_data()[0]


def publish_launcher(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".appimage-") as work:
        staged = Path(work) / "launcher.desktop"
        staged.write_text(data, encoding="utf-8")
        os.link(staged, path)


def install_image(source, name, category):
    image_kind(source)
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    filename = re.sub(r"[^a-zA-Z0-9._-]+", "-", source.stem).strip(".-") or "AppImage"
    destination = IMAGE_DIR / (filename[:200] + ".AppImage")
    already_in_place = source.parent.resolve() == IMAGE_DIR.resolve() and not source.is_symlink()
    if already_in_place:
        destination = source.resolve()
    launcher = MENU_DIR / f"local.appimage.{filename[:200]}.desktop"
    data = launcher_data(name, destination, category, "application-x-executable")
    if launcher.exists() or launcher.is_symlink():
        raise ValueError("This AppImage already has an installer menu entry.")
    if already_in_place:
        previous_mode = stat.S_IMODE(destination.stat().st_mode)
        destination.chmod(previous_mode | stat.S_IXUSR)
        try:
            publish_launcher(launcher, data)
        except OSError:
            destination.chmod(previous_mode)
            raise
        return
    with tempfile.TemporaryDirectory(dir=IMAGE_DIR, prefix=".appimage-") as work:
        staged = Path(work) / "image"
        shutil.copyfile(source, staged)
        staged.chmod(0o755)
        os.link(staged, destination)
        try:
            publish_launcher(launcher, data)
        except OSError:
            destination.unlink()
            raise


class Installer(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=APP_NAME, default_width=460)
        self.source = None
        self.busy = False
        self.finished = False
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        for edge in ("top", "bottom", "start", "end"):
            getattr(body, f"set_margin_{edge}")(24)
        self.set_child(body)

        self.heading = Gtk.Label(label="Add an AppImage to your menu", xalign=0, wrap=True)
        self.heading.add_css_class("title-2")
        body.append(self.heading)

        self.choose = Gtk.Button(label="Drop an AppImage here or browse…")
        self.choose.set_size_request(-1, 84)
        self.choose.connect("clicked", self.browse)
        body.append(self.choose)
        self.drop_target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        self.drop_target.connect("drop", self.drop)
        self.add_controller(self.drop_target)

        self.form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, visible=False)
        body.append(self.form)
        self.name = Gtk.Entry()
        self.name.connect("changed", self.update_install_button)
        self.category = Gtk.DropDown.new_from_strings([label for _, label in CATEGORIES])
        self.category.connect("notify::selected", self.update_install_button)
        for label, widget in (("_App name", self.name), ("Menu _category", self.category)):
            self.form.append(Gtk.Label(label=label, use_underline=True, mnemonic_widget=widget, xalign=0))
            self.form.append(widget)

        self.status = Gtk.Label(xalign=0, wrap=True, visible=False)
        body.append(self.status)
        self.install = Gtk.Button(label="Install", sensitive=False, halign=Gtk.Align.END)
        self.install.add_css_class("suggested-action")
        self.install.connect("clicked", self.install_clicked)
        body.append(self.install)
        self.set_default_widget(self.install)
        self.name.set_activates_default(True)
        self.connect("close-request", lambda *_: self.busy)

    def browse(self, *_):
        chooser = Gtk.FileDialog(title="Choose an AppImage")
        file_filter = Gtk.FileFilter()
        file_filter.add_suffix("AppImage")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(file_filter)
        chooser.set_filters(filters)
        chooser.set_default_filter(file_filter)
        chooser.open(self, None, self.file_chosen)

    def file_chosen(self, chooser, result):
        try:
            file = chooser.open_finish(result)
        except GLib.Error:
            return
        self.select(file)

    def drop(self, _target, files, _x, _y):
        if self.busy or self.finished:
            return False
        paths = files.get_files()
        if len(paths) != 1:
            self.set_status("Drop one AppImage at a time.")
            return False
        return self.select(paths[0])

    def select(self, file):
        path = file.get_path()
        if not path:
            self.set_status("Choose an AppImage stored on this computer.")
            return False
        self.source = None
        self.form.hide()
        self.set_status("Reading AppImage…")
        self.run_worker(inspect_image, (Path(path),), self.inspected, Path(path))
        return True

    def run_worker(self, operation, args, handler, *context):
        self.busy = True
        self.choose.set_sensitive(False)
        self.form.set_sensitive(False)
        self.update_install_button()

        def work():
            try:
                result, error = operation(*args), None
            except (OSError, ValueError) as failure:
                result, error = None, failure
            GLib.idle_add(self.worker_done, handler, result, error, context)

        threading.Thread(target=work, daemon=True).start()

    def worker_done(self, handler, result, error, context):
        self.busy = False
        self.choose.set_sensitive(True)
        self.form.set_sensitive(True)
        handler(result, error, *context)
        self.update_install_button()
        return GLib.SOURCE_REMOVE

    def inspected(self, details, error, path):
        if error:
            self.choose.set_label("Drop an AppImage here or browse…")
            self.set_status(str(error))
            return
        self.source = path
        name, category = details
        self.choose.set_label("Choose another AppImage…")
        self.name.set_text(name)
        self.category.set_selected(category)
        self.form.show()
        self.set_status("")

    def set_status(self, message):
        self.status.set_text(message)
        self.status.set_visible(bool(message))

    def update_install_button(self, *_):
        ready = self.source and self.name.get_text().strip() and self.category.get_selected()
        self.install.set_sensitive(self.finished or bool(ready and not self.busy))

    def install_clicked(self, *_):
        if self.finished:
            self.close()
            return
        name = self.name.get_text().strip()
        category = CATEGORIES[self.category.get_selected()][0]
        self.set_status("Adding to the app menu…")
        self.run_worker(install_image, (self.source, name, category), self.installed, name)

    def installed(self, _result, error, name):
        if isinstance(error, FileExistsError):
            self.set_status("A file with this name already exists. Your download was kept.")
        elif error:
            self.set_status(str(error))
        else:
            self.finished = True
            self.heading.set_text("Added to the app menu")
            self.choose.hide()
            self.form.hide()
            self.set_status(f"You can now open {name} from your app menu.")
            self.install.set_label("Done")
            self.install.grab_focus()


def main():
    if sys.argv[1:] == ["--add-to-menu"]:
        launcher = MENU_DIR / f"{APP_ID}.desktop"
        data = launcher_data(APP_NAME, Path(__file__).resolve(), "Utility", "system-software-install")
        publish_launcher(launcher, data)
        print(launcher)
        return 0
    app = Gtk.Application(application_id=APP_ID)

    def activate(application):
        window = application.get_active_window() or Installer(application)
        window.present()

    app.connect("activate", activate)
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
