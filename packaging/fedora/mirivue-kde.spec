# SPDX-FileCopyrightText: 2026 Mirivue contributors
# SPDX-License-Identifier: MIT
Name: mirivue-kde
Version: 1.3.0
Release: 1%{?dist}
Summary: Gestionnaire de fichiers multimedia pour KDE Plasma
License: GPL-3.0-or-later AND GPL-2.0-or-later AND MIT AND BSD-2-Clause AND CC0-1.0
Source0: Mirivue-1.3.0-KDE.tar.gz
Source1: valider-appstream.py
Source2: LICENSE-KIT.txt
ExclusiveArch: x86_64 aarch64
BuildRequires: gcc-c++, cmake, ninja-build, extra-cmake-modules, appstream, desktop-file-utils
BuildRequires: qt6-qtbase-devel
BuildRequires: kf6-kio-devel >= 6.21, kf6-kcolorscheme-devel, kf6-knewstuff-devel
BuildRequires: kf6-kwindowsystem-devel, kf6-kguiaddons-devel
BuildRequires: kf6-kwidgetsaddons-devel, kf6-ktextwidgets-devel, kf6-ki18n-devel
BuildRequires: kf6-kconfig-devel, kf6-kcoreaddons-devel, kf6-kiconthemes-devel
BuildRequires: kf6-kjobwidgets-devel, kf6-kxmlgui-devel, kf6-kconfigwidgets-devel
BuildRequires: kf6-kservice-devel, kf6-kparts-devel, python3-devel
Requires: python3 >= 3.11
Requires: python3-pyside6 >= 6.8
Requires: python3-pyside6 < 7
Requires: python3-shiboken6, python3-pillow, python3-mutagen
Requires: qt6-qtmultimedia, qt6-qtpdf
# The launcher selects GStreamer when Qt ships its backend plugin.
# autoaudiosink/pulsesink and the basic audio/video decoders are required.
Requires: gstreamer1-plugins-good
Requires: /usr/bin/ffmpeg, /usr/bin/ffprobe
Requires: mediainfo, ark, 7zip, unar, perl-Image-ExifTool
Requires: /usr/bin/mkvpropedit, /usr/bin/mkvextract
Requires: kf6-kio >= 6.21, kdialog, appstream
Recommends: konsole, kio-extras
%global debug_package %{nil}
%global __brp_python_bytecompile %{nil}

%description
Mirivue KDE 1.3.0 avec assistants KIO et moteur de vue natif compiles.

%prep
%setup -q -n Mirivue-1.3.0-KDE
# Le lanceur doit aussi trouver GStreamer dans le repertoire lib64 de Fedora.
sed -i 's|/usr/lib/qt6/plugins/multimedia/libgstreamermediaplugin.so|%{_libdir}/qt6/plugins/multimedia/libgstreamermediaplugin.so|' Lancer.sh

%build
# Embed the exact RPM release automatically for every subsequent build.
sed -i "s/^BUILD_REVISION = .*/BUILD_REVISION = '%{release}.%{_arch}'/" mirivue/__init__.py
cmake -S native -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr -DCMAKE_CXX_FLAGS="%{optflags}"
cmake --build build --parallel %{_smp_build_ncpus}

%install
install -d %{buildroot}%{_libdir}/mirivue-kde/tools %{buildroot}%{_bindir}
cp -a mirivue Lancer.sh %{buildroot}%{_libdir}/mirivue-kde/
chmod 755 %{buildroot}%{_libdir}/mirivue-kde/Lancer.sh
for helper in mirivue-job-progress mirivue-kio-list mirivue-kio-open mirivue-kio-applications mirivue-kio-empty-trash mirivue-kio-places mirivue-kio-preview mirivue-kio-service mirivue-kio-transfer; do
 install -m755 build/$helper %{buildroot}%{_libdir}/mirivue-kde/tools/
done
for lib in libmirivue-kio-places-widget.so libmirivue-item-presentation.so libmirivue-dolphin-view.so; do
 install -m755 build/$lib %{buildroot}%{_libdir}/mirivue-kde/tools/
done
ln -s ../%{_lib}/mirivue-kde/Lancer.sh %{buildroot}%{_bindir}/mirivue-kde
install -Dm644 mirivue/icons/mirivue-256.png %{buildroot}%{_datadir}/icons/hicolor/256x256/apps/org.pdenams.Mirivue.Qt.png
install -Dm644 mirivue/icons/mirivue.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/org.pdenams.Mirivue.Qt.svg
install -d %{buildroot}%{_datadir}/applications
cat > %{buildroot}%{_datadir}/applications/org.pdenams.Mirivue.Qt.desktop <<'DESKTOP'
[Desktop Entry]
Type=Application
Version=1.0
Name=Mirivue KDE
GenericName=Gestionnaire de fichiers
Comment=Parcourir, organiser et analyser les fichiers
Exec=/usr/bin/mirivue-kde %U
TryExec=/usr/bin/mirivue-kde
Icon=org.pdenams.Mirivue.Qt
Terminal=false
StartupNotify=true
StartupWMClass=org.pdenams.Mirivue.Qt
Categories=Qt;KDE;System;FileTools;FileManager;
MimeType=inode/directory;
DESKTOP
install -d %{buildroot}%{_datadir}/licenses/%{name}/dolphin-engine
cp -a LICENSE LICENSES LICENCES-TIERS.md %{buildroot}%{_datadir}/licenses/%{name}/
cp -a native/dolphin-engine/LICENSES native/dolphin-engine/UPSTREAM.json native/dolphin-engine/README.md %{buildroot}%{_datadir}/licenses/%{name}/dolphin-engine/
cp native/*UPSTREAM.json %{buildroot}%{_datadir}/licenses/%{name}/

install -Dm644 packaging/org.pdenams.Mirivue.Qt.metainfo.xml %{buildroot}%{_datadir}/metainfo/org.pdenams.Mirivue.Qt.metainfo.xml
install -Dm644 packaging/mirivue-local.xml %{buildroot}%{_datadir}/swcatalog/xml/mirivue-local.xml

install -m644 %{SOURCE2} %{buildroot}%{_datadir}/licenses/%{name}/LICENSE-KIT.txt
install -m644 mirivue/icons/NOTICE.md %{buildroot}%{_datadir}/licenses/%{name}/NOTICE-ICONES.md
install -m644 MENTIONS-RC195-r3.md %{buildroot}%{_datadir}/licenses/%{name}/MENTIONS-RC195-r3.md

install -m644 VERIFICATION-KDE-r4.md %{buildroot}%{_datadir}/licenses/%{name}/VERIFICATION-KDE-r4.md
cp -a packaging/preuves-kde %{buildroot}%{_datadir}/licenses/%{name}/
install -d %{buildroot}%{_datadir}/licenses/%{name}/notices-kde
cp native/dolphin-engine/settings/*.license mirivue/servicemenu.knsrc.license %{buildroot}%{_datadir}/licenses/%{name}/notices-kde/

bash packaging/install_docs.sh "%{buildroot}%{_docdir}/%{name}"

%check
python3 "%{SOURCE1}" --self-test
appstreamcli validate --no-net packaging/org.pdenams.Mirivue.Qt.metainfo.xml
appstreamcli validate --no-net packaging/mirivue-local.xml
desktop-file-validate %{buildroot}%{_datadir}/applications/org.pdenams.Mirivue.Qt.desktop
python3 -m compileall -q mirivue
for helper in mirivue-kio-service mirivue-kio-list libmirivue-dolphin-view.so libmirivue-kio-places-widget.so libmirivue-item-presentation.so; do
 file="%{buildroot}%{_libdir}/mirivue-kde/tools/$helper"
 test -x "$file" || exit 1
 deps=$(LC_ALL=C ldd "$file") || exit 1
 if echo "$deps" | grep 'not found'; then exit 1; fi
done

%files
%doc %{_docdir}/%{name}/
%{_bindir}/mirivue-kde
%{_libdir}/mirivue-kde/
%{_datadir}/applications/org.pdenams.Mirivue.Qt.desktop
%{_datadir}/icons/hicolor/256x256/apps/org.pdenams.Mirivue.Qt.png
%{_datadir}/icons/hicolor/scalable/apps/org.pdenams.Mirivue.Qt.svg
%license %{_datadir}/licenses/%{name}/

%{_datadir}/metainfo/org.pdenams.Mirivue.Qt.metainfo.xml
%{_datadir}/swcatalog/xml/mirivue-local.xml

%changelog
* Thu Dec 31 2026 Mirivue contributors - 1.3.0-1
- Reconcile stable 1.2.1 and RC3; qualify final native KIO candidate.

* Tue Dec 29 2026 Mirivue contributors - 1.3.0-0.3.rc3
- Report skipped items as partial transfers and preserve archives.
- Clear receipts only for verified no-change conflicts or rejected transfers.

* Sat Dec 26 2026 Mirivue contributors - 1.3.0-0.2.rc2
- Recheck native Trash contents from the Places context menu, without navigation.

* Thu Dec 24 2026 Mirivue contributors - 1.3.0-0.1.rc1
- Native KIO inventory events, folder tree, recursive remote search and size.

* Tue Dec 29 2026 Mirivue contributors - 1.2.1-1
- Report skipped items as partial transfers and preserve archives.
- Clear receipts only for verified no-change conflicts or rejected transfers.

* Wed Dec 23 2026 Mirivue contributors - 1.2.0-1
- Fix Edit menu selection, incorporate the RC1 and RC2 improvements.

* Thu Dec 17 2026 Mirivue contributors - 1.2.0-0.2.rc2
- Restore local watches after navigation and sanitize saved URLs.
- Independent hidden files, progressive KIO inventory and native library checks.

* Wed Dec 09 2026 Mirivue contributors - 1.0.8-1
- Ignore user-installed Python packages at launch to prevent Qt library conflicts.

* Wed Dec 02 2026 Mirivue contributors - 1.0.7-1
- Preserve customized toolbar icons.

* Wed Nov 25 2026 Mirivue contributors - 1.0.6-1
- Keep the main menus attached to the application window.
- Avoid a synchronous filesystem-capacity query in the KIO command loop.

* Tue Nov 17 2026 Mirivue contributors - 1.0.5-1
- Show the default application icon in the file context menu.

* Mon Nov 16 2026 Mirivue contributors - 1.0.4-1
- Verify RPM 5 and RPM 6 source payload paths and allow safe verification retries.

* Mon Nov 16 2026 Mirivue contributors - 1.0.3-1
- Keep startup hidden-items policy through folder navigation and new tabs.

* Mon Nov 16 2026 Mirivue contributors - 1.0.2-1
- Honor hidden-items startup policy in every initial pane and restored tab.

* Sat Nov 14 2026 Mirivue contributors - 1.0.1-1
- Normalize bulk rename word capitalization and clarify its label.

* Sun Nov 08 2026 Mirivue contributors - 1.0.0-0.201.beta6.1
- KIO acts on exactly the selected item: names ending with spaces, symlinks, remote deletion.
- Move to Trash only for items with a local path; dangling symlinks are listed.

* Thu Nov 05 2026 Mirivue contributors - 1.0.0-0.200.beta5.1
- Native KDE properties and single rename; shared cancellable KIO inventory.
- Keep the full bulk/XMP rename transaction and remove duplicate video generation.

* Thu Nov 05 2026 Mirivue contributors - 1.0.0-0.199.beta4.2
- Keep cancelled native undo operations out of the redo history.

* Thu Nov 05 2026 Mirivue contributors - 1.0.0-0.199.beta4.1
- Use public KIO paste API in the GUI process; preserve native history and test dialogs.

* Thu Nov 05 2026 Mirivue contributors - 1.0.0-0.198.beta3.1
- Remove unused Python transfer engine; keep KIO operations and expand failure checks.

* Thu Nov 05 2026 Mirivue contributors - 1.0.0-0.197.beta2.1
- Consolidation beta: native KIO integration tests, navigation regressions and clearer incident reports.

* Thu Nov 05 2026 Mirivue contributors - 1.0.0-0.196.beta1.11
- Harden source cleanup, background shutdown and session diagnostics.

* Tue Nov 03 2026 Mirivue contributors - 1.0.0-0.196.beta1.9
- Remove speculative Python upper bounds; add continuous runtime and Rawhide checks.

* Tue Nov 03 2026 Mirivue contributors - 1.0.0-0.196.beta1.8
- Accept Python 3.15 for Fedora 45; keep Python 3.16 outside the supported range.

* Sat Oct 31 2026 Mirivue contributors - 1.0.0-0.196.beta1.3
- Ship and verify updated installation and publication guides.

* Thu Oct 29 2026 Pascal Denamiel - 1.0.0-0.196.beta1.2
- Verify upstream KDE REUSE declarations; preserve licensing evidence.

* Thu Oct 29 2026 Pascal Denamiel - 1.0.0-0.196.beta1.2
- Clarify packaging, icon and metadata licenses; keep unresolved provenance documented.

* Thu Oct 29 2026 Pascal Denamiel - 1.0.0-0.196.beta1.2
- Include validator as Source1; make SRPM self-contained.

* Thu Oct 29 2026 Pascal Denamiel - 1.0.0-0.195.rc195
- Add AppStream metadata and local catalog; avoid blocking GUI smoke test.
