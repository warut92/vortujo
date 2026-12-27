#!/bin/bash
# Build Vortujo-x86_64.AppImage. Needs: git, curl, python3 with pip and lxml.
#   ./build_appimage.sh            build, reusing what is already in $BUILD
#   ./build_appimage.sh --update   fetch the newest Reta Vortaro data first
set -euo pipefail
cd "$(dirname "$0")"
HERE=$PWD
BUILD=${BUILD:-$HERE/build}
OUT=$HERE/Vortujo-x86_64.AppImage
GH=https://github.com
mkdir -p "$BUILD"/{src,grundo,tools}

get_repo() {   # name parent-dir sparse-dirs...
    local name=$1 dir=$2/$1; shift 2
    if [ ! -d "$dir" ]; then
        git clone -q --depth 1 --filter=blob:none --sparse "$GH/revuloj/$name.git" "$dir"
        git -C "$dir" sparse-checkout set "$@"
    elif [ -n "${UPDATE:-}" ]; then
        git -C "$dir" fetch -q --depth 1 origin HEAD
        git -C "$dir" checkout -q --detach FETCH_HEAD
    fi
}
get() { [ -s "$2" ] || { curl -sfL -o "$2.part" "$1" && mv "$2.part" "$2"; }; }
get_python() {
    [ -s "$BUILD/tools/python.AppImage" ] && return
    local url
    url=$(curl -sf https://api.github.com/repos/niess/python-appimage/releases/tags/python3.11 |
        grep -o 'https://[^"]*cp311-manylinux2014_x86_64.AppImage' | head -1)
    get "$url" "$BUILD/tools/python.AppImage"
}
get_qt() {
    [ -d "$BUILD/qt" ] && return
    python3 -m pip install -q --no-deps --only-binary=:all: --python-version 3.11 --abi cp311 \
        --abi abi3 --abi none --platform manylinux2014_x86_64 --platform manylinux_2_17_x86_64 \
        --platform manylinux1_x86_64 --target "$BUILD/qt.part" \
        PyQt5==5.15.11 PyQt5-Qt5==5.15.19 PyQt5-sip==12.20.2
    mv "$BUILD/qt.part" "$BUILD/qt"
}
get_lxml() {   # for app/update.py
    [ -d "$BUILD/lxml" ] && return
    python3 -m pip install -q --no-deps --only-binary=:all: --python-version 3.11 \
        --platform manylinux2014_x86_64 --target "$BUILD/lxml.part" lxml==5.4.0
    mv "$BUILD/lxml.part" "$BUILD/lxml"
}
extract() {    # appimage dir
    [ -d "$2" ] && return
    chmod +x "$1"
    local t; t=$(mktemp -d "$BUILD/x.XXXX")
    (cd "$t" && "$1" --appimage-extract >/dev/null)
    mv "$t/squashfs-root" "$2"; rmdir "$t"
}

[ "${1:-}" = --update ] && { UPDATE=1; rm -f "$BUILD/revo.db"; }
pids=()
get_repo revo-fonto "$BUILD/src" revo cfg & pids+=($!)
get_repo voko-grundo "$BUILD/grundo" dtd cfg & pids+=($!)
get $GH/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage \
    "$BUILD/tools/appimagetool-x86_64.AppImage" & pids+=($!)
get $GH/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64 \
    "$BUILD/tools/runtime" & pids+=($!)
get_python & pids+=($!)
get_qt & pids+=($!)
get_lxml & pids+=($!)
for p in "${pids[@]}"; do wait "$p"; done
extract "$BUILD/tools/python.AppImage" "$BUILD/tools/pyroot"
extract "$BUILD/tools/appimagetool-x86_64.AppImage" "$BUILD/tools/aitool"

if [ ! -s "$BUILD/revo.db" ]; then
    cp -r "$BUILD/grundo/voko-grundo/dtd" "$BUILD/src/revo-fonto/"
    python3 -I -B app/build_db.py "$BUILD/src/revo-fonto" "$BUILD/grundo/voko-grundo" "$BUILD/revo.db.part"
    mv "$BUILD/revo.db.part" "$BUILD/revo.db"
fi

# ---- AppDir ---------------------------------------------------------------
A=$BUILD/AppDir
rm -rf "$A"
mkdir -p "$A/usr/app" "$A/usr/compat"
cp -a "$BUILD/tools/pyroot/opt" "$A/opt"
cp -a "$BUILD/tools/pyroot/usr/lib" "$A/usr/lib"
PY=$A/opt/python3.11/lib/python3.11
(cd "$PY" && rm -rf site-packages/* ensurepip idlelib lib2to3 distutils unittest tkinter pydoc_data \
    test lib-dynload/_tkinter* config-*)
rm -rf "$A"/usr/lib/lib{tcl,tk}8.6.so "$A/opt/_internal" "$A/opt/python3.11/include"

SP=$PY/site-packages/PyQt5
mkdir -p "$SP/Qt5/lib" "$SP/Qt5/plugins"
Q=$BUILD/qt/PyQt5
cp "$Q"/__init__.py "$Q"/sip*.so "$Q"/Qt{Core,Gui,Widgets}.abi3.so "$SP/"
for l in Core Gui Widgets DBus XcbQpa WaylandClient Svg; do
    cp "$Q/Qt5/lib/libQt5$l.so.5" "$SP/Qt5/lib/"
done
cp "$Q"/Qt5/lib/libicu*.so.* "$SP/Qt5/lib/"
for p in platforminputcontexts platformthemes iconengines wayland-decoration-client \
         wayland-graphics-integration-client wayland-shell-integration; do
    cp -r "$Q/Qt5/plugins/$p" "$SP/Qt5/plugins/"
done
mkdir "$SP/Qt5/plugins/platforms"
cp "$Q"/Qt5/plugins/platforms/libq{xcb,offscreen,wayland-generic}.so "$SP/Qt5/plugins/platforms/"

mkdir "$PY/site-packages/lxml"
cp "$BUILD"/lxml/lxml/{__init__.py,etree.*.so,_elementpath.*.so} "$PY/site-packages/lxml/"

# X11 helper libraries that a minimal desktop may lack
for l in icccm image keysyms randr render render-util shape shm sync util xfixes xinerama xkb; do
    cp -L /usr/lib/x86_64-linux-gnu/libxcb-$l.so.? "$A/usr/compat/"
done
cp -L /usr/lib/x86_64-linux-gnu/libxkbcommon{,-x11}.so.0 "$A/usr/compat/"

cp -r app/*.py app/vortaro.png app/smb "$BUILD/revo.db" "$A/usr/app/"
rm -rf "$A/usr/app/__pycache__"
mkdir -p "$A/usr/app/grundo/cfg"
cp "$BUILD"/grundo/voko-grundo/cfg/{fakoj,stiloj,lingvoj}.xml "$A/usr/app/grundo/cfg/"
cp -r "$BUILD/grundo/voko-grundo/dtd" "$A/usr/app/grundo/dtd"
cp app/vortaro.png "$A/vortujo.png"
ln -s vortujo.png "$A/.DirIcon"
cat > "$A/vortujo.desktop" <<'END'
[Desktop Entry]
Type=Application
Name=Vortujo
Comment=Offline Esperanto dictionary from the data of Reta Vortaro
Comment[th]=พจนานุกรมเอสเปรันโตออฟไลน์ จากข้อมูลของ Reta Vortaro
Comment[eo]=Senreta vortaro el la datumoj de Reta Vortaro
Exec=vortujo
Icon=vortujo
StartupWMClass=vortujo
Categories=Education;Dictionary;
END
cat > "$A/AppRun" <<'END'
#!/bin/sh
D=$(dirname "$(readlink -f "$0")")
export LD_LIBRARY_PATH="$D/usr/compat${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$D/opt/python3.11/bin/python3.11" -I -B "$D/usr/app/vortaro.py" "$@"
END
chmod +x "$A/AppRun"

ARCH=x86_64 "$BUILD/tools/aitool/AppRun" -n --runtime-file "$BUILD/tools/runtime" \
    "$A" "$OUT.part" > "$BUILD/appimagetool.log" 2>&1 || { cat "$BUILD/appimagetool.log"; exit 1; }
mv "$OUT.part" "$OUT"
ls -lh "$OUT"
