#!/bin/sh
# install.sh — установка InkMurino (GTK3 + OpenCV stop-motion студия)
# Запуск из каталога, где лежат inkmurino.py, inkmurino.desktop, inkmurino.svg

set -e

# ---------- проверка файлов ----------
for f in inkmurino.py inkmurino.desktop inkmurino.svg; do
    if [ ! -f "$f" ]; then
        echo "Ошибка: файл $f не найден в текущем каталоге." >&2
        exit 1
    fi
done

# ---------- sudo, если запущено не от root ----------
if [ "$(id -u)" = "0" ]; then
    SUDO=""
else
    SUDO="sudo"
    if ! command -v sudo >/dev/null 2>&1; then
        echo "Ошибка: запустите скрипт от root или установите sudo." >&2
        exit 1
    fi
fi

# ---------- копирование файлов ----------
echo ">> Копирование файлов..."

$SUDO install -D -m 755 inkmurino.py          /usr/bin/inkmurino/inkmurino.py
$SUDO install -D -m 644 inkmurino.desktop     /usr/share/applications/inkmurino.desktop
$SUDO install -D -m 644 inkmurino.svg         /usr/share/icons/hicolor/scalable/apps/inkmurino.svg

# ---------- установка зависимостей ----------
# Программе нужны: PyGObject (модуль gi), GTK3 (GIR-описания) и OpenCV (модуль cv2)

if command -v apt-get >/dev/null 2>&1; then
    echo ">> Пакетный менеджер: apt (Debian/Ubuntu)"
    $SUDO apt-get update
    $SUDO apt-get install -y python3-gi gir1.2-gtk-3.0 python3-opencv

elif command -v dnf >/dev/null 2>&1; then
    echo ">> Пакетный менеджер: dnf (Fedora/RHEL)"
    $SUDO dnf install -y python3-gobject gtk3 python3-opencv

elif command -v zypper >/dev/null 2>&1; then
    echo ">> Пакетный менеджер: zypper (openSUSE)"
    $SUDO zypper install -y python3-gobject gtk3 python3-opencv

elif command -v pacman >/dev/null 2>&1; then
    echo ">> Пакетный менеджер: pacman (Arch Linux)"
    $SUDO pacman -Sy --needed --noconfirm python-gobject gtk3 opencv python-opencv

elif command -v emerge >/dev/null 2>&1; then
    echo ">> Пакетный менеджер: emerge (Gentoo)"
    $SUDO emerge --ask dev-python/pygobject:3 dev-python/opencv-python x11-libs/gtk+:3

elif command -v apk >/dev/null 2>&1; then
    echo ">> Пакетный менеджер: apk (Alpine Linux)"
    $SUDO apk add py3-gobject3 gtk+3.0 py3-opencv

else
    echo ">> Системный пакетный менеджер не найден."
    echo ">> Пробуем pip (нужны установленные GTK3 и PyGObject-библиотеки):"
    if command -v pip3 >/dev/null 2>&1; then
        pip3 install --user opencv-python
    elif command -v pip >/dev/null 2>&1; then
        pip install --user opencv-python
    else
        echo "Ошибка: ни одного пакетного менеджера и pip не найдено." >&2
        exit 1
    fi
fi

# ---------- проверка ----------
echo ">> Проверяем, что модули импортируются:"
python3 -c "import gi, cv2; gi.require_version('Gtk', '3.0'); from gi.repository import Gtk" \
    && echo "OK: gi, GTK3 и cv2 на месте" \
    || echo "Внимание: что-то не импортировалось — проверьте вывод выше." >&2

echo ">> Готово! Запуск: python3 /usr/bin/inkmurino/inkmurino.py И/ИЛИ по клику на иконку InkMurino в лаунчере вашего DE."
