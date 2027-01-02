#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Démarre une VM Fedora KDE Live jetable sous QEMU/KVM et en tire des preuves.

Frontière de confiance : l'invité n'a ni réseau (restrict=on), ni dossier de
l'hôte partagé, ni secret. Seuls entrent : l'ISO vérifiée et un ISO de scripts
(et, pour le scénario Mirivue, un dépôt RPM hors ligne). Seuls sortent : la
console série, des captures QMP et les rapports.

Codes : 0 preuves complètes ; 1 preuves invalides ; 2 KVM/QEMU indisponible ;
3 invité muet, délai dépassé ou pilote en erreur. Jamais de « skipped ».
"""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ICI = Path(__file__).resolve().parent
ATTENDUS_PROCESSUS = ['plasmashell', 'kwin_wayland', 'xdg-desktop-portal', 'xdg-desktop-portal-kde']
ATTENDUS_DBUS = ['org.kde.KWin', 'org.freedesktop.portal.Desktop', 'org.freedesktop.impl.portal.desktop.kde']
JALONS_CAPTURE = ('session', 'mirivue-ouvert', 'interaction')
JALONS_ADMIN = ('session','admin-reader-idle','admin-reader-polkit','admin-reader-cancelled')
JALONS_SAISIE = ('saisie-avant', 'saisie-apres')
ANSI = re.compile(r'\x1b(\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|[@-Z\\-_])')


class ErreurPilote(RuntimeError):
    pass


def nettoyer(texte):
    """Retire les séquences ANSI/OSC et les retours chariot de la console série."""
    return ANSI.sub('', texte).replace('\r', '')


def analyser(texte):
    """Extrait les lignes `clé=valeur` du bloc de l'invité (le dernier bloc complet)."""
    texte = nettoyer(texte)
    if 'TESTLAB-INVITE-DEBUT' not in texte:
        return {}
    bloc = texte.rsplit('TESTLAB-INVITE-DEBUT', 1)[-1].split('TESTLAB-INVITE-FIN')[0]
    return {m.group(1): m.group(2).strip()
            for m in re.finditer(r'^([A-Za-z][A-Za-z0-9_.:-]*)=(.*)$', bloc, re.M)}


def _entier(texte, defaut=0):
    try:
        return int(texte)
    except (TypeError, ValueError):
        return defaut


def verdict_session(m):
    """Preuves de la session Plasma Wayland (indépendantes de Mirivue)."""
    erreurs = []
    if m.get('session_Type') != 'wayland':
        erreurs.append(f"session_Type={m.get('session_Type')!r} ≠ wayland")
    if m.get('plasmashell_XDG_SESSION_TYPE') != 'wayland':
        erreurs.append('plasmashell sans XDG_SESSION_TYPE=wayland')
    for p in ATTENDUS_PROCESSUS:
        if not m.get(f'proc_{p}', '').startswith('present'):
            erreurs.append(f'processus {p} absent')
    for n in ATTENDUS_DBUS:
        if m.get(f'dbus_{n}') != 'present':
            erreurs.append(f'nom D-Bus {n} absent')
    r = re.search(r'qt_wayland_maps=(\d+) qt_xcb_maps=(\d+)', m.get('proc_plasmashell', ''))
    if not (r and int(r[1]) > 0 and int(r[2]) == 0):
        erreurs.append('plasmashell : greffon Qt Wayland non prouvé ou greffon xcb chargé')
    return erreurs


def verdict_mirivue(m, attendu):
    """Preuves du scénario Mirivue : RPM du commit, Wayland natif, interaction."""
    e = []
    if m.get('reseau') != 'absent':
        e.append(f"réseau de l'invité non prouvé absent ({m.get('reseau')!r})")
    if m.get('dnf_install_code') != '0':
        e.append(f"installation hors ligne en échec (code {m.get('dnf_install_code')!r})")
    if not attendu:
        e.append('valeurs attendues du RPM absentes : identité du paquet non vérifiable')
    else:
        if m.get('rpm_sha256_media') != attendu.get('rpm_sha256'):
            e.append('SHA-256 du RPM du média ≠ RPM construit par ce workflow')
        if m.get('mirivue_nevra') != attendu.get('rpm_nevra'):
            e.append(f"NEVRA installé {m.get('mirivue_nevra')!r} ≠ attendu {attendu.get('rpm_nevra')!r}")
    if not m.get('mirivue_fenetre', '').startswith('pid='):
        e.append('aucune fenêtre Mirivue vue par KWin')
    if m.get('mirivue_env_DISPLAY', 'inconnu') != '':
        e.append(f"DISPLAY défini pour Mirivue ({m.get('mirivue_env_DISPLAY', 'inconnu')!r})")
    if m.get('mirivue_XDG_SESSION_TYPE') != 'wayland':
        e.append('Mirivue sans XDG_SESSION_TYPE=wayland')
    if not (_entier(m.get('mirivue_qt_wayland_maps')) > 0 and _entier(m.get('mirivue_qt_xcb_maps'), 1) == 0):
        e.append('Mirivue : greffon Qt Wayland non prouvé ou greffon xcb chargé')
    if _entier(m.get('mirivue_sockets_x11'), 1) != 0:
        e.append('Mirivue connecté à un socket X11 (XWayland)')
    if _entier(m.get('mirivue_sockets_wayland')) < 1:
        e.append('aucune connexion Wayland observée pour Mirivue')
    if not m.get('mirivue_pid') or m.get('fm1_pid') != m.get('mirivue_pid'):
        e.append('org.freedesktop.FileManager1 n’appartient pas au processus Mirivue')
    if _entier(m.get('mirivue_bus_instance')) < 1:
        e.append('nom D-Bus d’instance Mirivue absent')
    if m.get('interaction_ok') == 'oui':
        # La fenêtre ouverte par FileManager1 doit être Wayland native elle aussi.
        if m.get('interaction_env_DISPLAY', 'inconnu') != '':
            e.append('DISPLAY défini pour la fenêtre ouverte par FileManager1')
        if not (_entier(m.get('interaction_qt_wayland_maps')) > 0 and _entier(m.get('interaction_qt_xcb_maps'), 1) == 0):
            e.append('fenêtre d’interaction : greffon Qt Wayland non prouvé ou greffon xcb chargé')
        if _entier(m.get('interaction_sockets_x11'), 1) != 0:
            e.append('fenêtre d’interaction connectée à XWayland')
        if _entier(m.get('interaction_sockets_wayland')) < 1:
            e.append('aucune connexion Wayland observée pour la fenêtre d’interaction')
    else:
        e.append(f"interaction FileManager1 non constatée ({m.get('interaction_titre', '?')!r})")
    return e


NOM_DOSSIER_SAISI = 'Dossier TestLab 1'


def verdict_saisie(m):
    """Preuves de l'opération de fichier réelle faite au clavier/souris (QMP) dans Mirivue.

    Le script de l'invité s'exécute en root et ne crée jamais ce dossier : il constate
    seulement qu'il existe et qui en est propriétaire (liveuser = processus Mirivue)."""
    e = []
    if m.get('saisie_dossier_cree') != 'oui':
        e.append(f"dossier « {NOM_DOSSIER_SAISI} » non créé par Mirivue après la saisie clavier/souris")
    if m.get('saisie_proprietaire') != 'liveuser':
        e.append(f"propriétaire du dossier créé : {m.get('saisie_proprietaire')!r} ≠ 'liveuser'")
    if m.get('saisie_contenu_alpha') != 'Dossier TestLab 1 a.txt':
        e.append(f"contenu du dossier jetable inattendu : {m.get('saisie_contenu_alpha')!r}")
    if m.get('saisie_fichier_intact') != 'oui':
        e.append('le fichier témoin a.txt a été modifié')
    return e


def verdict_captures(captures, exigees):
    """Au moins une capture valide pour chaque jalon exigé."""
    e = []
    for jalon in exigees:
        if not any(c['jalon'] == jalon and c['valide'] for c in captures):
            e.append(f'aucune capture valide pour le jalon « {jalon} »')
    return e


def verdict(m, attendu, mirivue=True, selinux='enforcing', captures=(), jalons_exiges=None, saisie=False):
    erreurs = verdict_session(m)
    if selinux == 'enforcing' and m.get('selinux') != 'Enforcing':
        erreurs.append(f"SELinux {m.get('selinux')!r} ≠ Enforcing")
    if mirivue:
        erreurs += verdict_mirivue(m, attendu)
    if saisie:
        erreurs += verdict_saisie(m)
    exigees = jalons_exiges if jalons_exiges is not None else (JALONS_CAPTURE if mirivue else ('session',))
    if saisie and jalons_exiges is None:
        exigees = tuple(exigees) + JALONS_SAISIE
    erreurs += verdict_captures(list(captures), exigees)
    return erreurs


def valider_ppm(donnees):
    """Une capture est valide si c'est un PPM P6 complet et non uniforme."""
    m = re.match(rb'P6\s+(\d+)\s+(\d+)\s+(\d+)\s', donnees)
    if not m:
        return False, 'en-tête PPM absent'
    largeur, hauteur = int(m[1]), int(m[2])
    corps = donnees[m.end():]
    if largeur < 320 or hauteur < 200:
        return False, f'dimensions invalides {largeur}x{hauteur}'
    if len(corps) < largeur * hauteur * 3:
        return False, 'image tronquée'
    pas = max(3, (len(corps) // 4096) // 3 * 3)
    if len({corps[i:i + 3] for i in range(0, len(corps) - 2, pas)}) < 8:
        return False, 'image quasi uniforme (écran vide)'
    return True, f'{largeur}x{hauteur}'


def valider_png(chemin):
    donnees = Path(chemin).read_bytes() if Path(chemin).exists() else b''
    if len(donnees) < 2000 or not donnees.startswith(b'\x89PNG\r\n\x1a\n'):
        return False, f'PNG invalide ({len(donnees)} octets)'
    return True, f'{len(donnees)} octets'


class Serie:
    """Console série de l'invité : journalisée, et pilotée (connexion liveuser)."""

    def __init__(self, chemin, journal, delai=30, proc=None):
        fin = time.time() + delai
        while True:
            try:
                self.sock = socket.socket(socket.AF_UNIX)
                self.sock.connect(str(chemin))
                break
            except OSError:
                if proc is not None and proc.poll() is not None:
                    raise ErreurPilote('QEMU a quitté avant d’ouvrir la console série')
                if time.time() > fin:
                    raise
                time.sleep(0.5)
        self.sock.setblocking(False)
        self.journal = open(journal, 'wb')
        self.texte = ''
        self.connecte = False
        self.lance = False
        self.depuis_login = None
        self.t0 = time.time()
        self.jalons = {}

    def pomper(self):
        try:
            while True:
                octets = self.sock.recv(65536)
                if not octets:
                    break
                self.journal.write(octets)
                self.journal.flush()
                self.texte += octets.decode(errors='replace')
                for nom, motif in (('noyau', 'Linux version'), ('virtio_gpu', 'Initialized virtio_gpu'),
                                   ('gestionnaire_connexion', 'Started plasmalogin'), ('invite_login', 'login: '),
                                   ('script_debut', 'TESTLAB-INVITE-DEBUT'),
                                   ('mirivue_ouvert', 'TESTLAB-JALON mirivue-ouvert'),
                                   ('script_fin', 'TESTLAB-INVITE-FIN')):
                    if nom not in self.jalons and motif in self.texte:
                        self.jalons[nom] = round(time.time() - self.t0, 1)
        except BlockingIOError:
            pass
        if not self.connecte and 'login: ' in self.texte[-200:]:
            self.sock.send(b'liveuser\n')
            self.connecte = True
            self.depuis_login = time.time()
        if self.connecte and not self.lance and time.time() - self.depuis_login > 8:
            cmd = 'sudo mkdir -p /mnt/t && sudo mount -o ro -L TESTLAB /mnt/t && sudo bash /mnt/t/invite.sh\n'
            self.sock.send(cmd.encode())
            self.lance = True


class Qmp:
    def __init__(self, chemin, delai=30, proc=None):
        fin = time.time() + delai
        while True:
            try:
                self.sock = socket.socket(socket.AF_UNIX)
                self.sock.connect(str(chemin))
                break
            except OSError:
                if proc is not None and proc.poll() is not None:
                    raise ErreurPilote(f'QEMU a quitté (code {proc.returncode}) avant d’ouvrir QMP')
                if time.time() > fin:
                    raise
                time.sleep(0.5)
        self.f = self.sock.makefile('rw')
        self.f.readline()
        self.commande('qmp_capabilities')

    def commande(self, nom, **args):
        """Exécute une commande QMP ; toute réponse `error` est une exception."""
        self.f.write(json.dumps({'execute': nom, 'arguments': args}) + '\n')
        self.f.flush()
        while True:
            ligne = json.loads(self.f.readline())
            if 'error' in ligne:
                raise ErreurPilote(f"QMP {nom} : {ligne['error']}")
            if 'return' in ligne:
                return ligne


def capturer(qmp, tmp, art, jalon, rang, t0, captures):
    """Prend une capture QMP, la valide (PPM puis PNG) et la consigne, valide ou non."""
    info = {'jalon': jalon, 't_s': round(time.time() - t0, 1), 'valide': False, 'detail': ''}
    captures.append(info)
    ppm = tmp / f'c{rang:03d}.ppm'
    try:
        qmp.commande('screendump', filename=str(ppm))
        ok, detail = valider_ppm(ppm.read_bytes() if ppm.exists() else b'')
        if not ok:
            info['detail'] = detail
            return info
        png = art / f'capture-{rang:03d}-{jalon}-{int(info["t_s"]):04d}s.png'
        with open(png, 'wb') as sortie:
            r = subprocess.run(['pnmtopng', str(ppm)], stdout=sortie, stderr=subprocess.PIPE)
        if r.returncode != 0:
            info['detail'] = f'pnmtopng code {r.returncode} : {r.stderr.decode(errors="replace")[:200]}'
            png.unlink(missing_ok=True)
            return info
        ok, detail = valider_png(png)
        info.update(valide=ok, detail=f'{detail} ; {png.name}')
        if not ok:
            png.unlink(missing_ok=True)
    except Exception as exc:  # une capture ratée ne doit pas masquer le reste
        info['detail'] = f'{type(exc).__name__}: {exc}'
    finally:
        ppm.unlink(missing_ok=True)
    return info


def qcodes_du_caractere(c):
    """Touches QMP (qcodes) pour un caractère : lettres, chiffres et espace uniquement."""
    if c == ' ':
        return ['spc']
    if c == '/':
        return ['slash']
    if c.isascii() and c.isalpha():
        return ['shift', c.lower()] if c.isupper() else [c]
    if c.isascii() and c.isdigit():
        return [c]
    raise ErreurPilote(f'caractère non géré pour la saisie QMP : {c!r}')


def envoyer_touches(qmp, touches, maintien_ms=80):
    """Appuie simultanément sur les touches (ex. ['ctrl', 'shift', 'n']) via QMP send-key."""
    qmp.commande('send-key', keys=[{'type': 'qcode', 'data': t} for t in touches], **{'hold-time': maintien_ms})


def taper_texte(qmp, texte, pause=0.12):
    for c in texte:
        envoyer_touches(qmp, qcodes_du_caractere(c))
        time.sleep(pause)


def cliquer_absolu(qmp, x, y):
    """Déplace le pointeur absolu (tablette USB, axes 0..32767) puis clic gauche."""
    def axe(nom, valeur):
        return {'type': 'abs', 'data': {'axis': nom, 'value': valeur}}

    def bouton(bas):
        return {'type': 'btn', 'data': {'down': bas, 'button': 'left'}}
    qmp.commande('input-send-event', events=[axe('x', x), axe('y', y)])
    time.sleep(0.4)
    qmp.commande('input-send-event', events=[bouton(True)])
    time.sleep(0.12)
    qmp.commande('input-send-event', events=[bouton(False)])


def saisie_dossier(qmp):
    """Séquence clavier/souris de création d'un dossier dans la fenêtre Mirivue (comme le
    scénario X11) : clic pour le focus, Entrée (ferme « Premiers pas »), Ctrl+L puis Échap
    (focus sur la vue), Ctrl+Maj+N, nom, Entrée."""
    cliquer_absolu(qmp, 16384, 16384)
    time.sleep(1.5)
    envoyer_touches(qmp, ['ret'])
    time.sleep(2.0)
    envoyer_touches(qmp, ['ctrl', 'l'])
    time.sleep(0.5)
    envoyer_touches(qmp, ['esc'])
    time.sleep(0.8)
    envoyer_touches(qmp, ['ctrl', 'shift', 'n'])
    time.sleep(3.0)
    taper_texte(qmp, NOM_DOSSIER_SAISI)
    time.sleep(0.5)
    envoyer_touches(qmp, ['ret'])


def extraire_noyau(iso, tmp, art):
    for src in ('/images/pxeboot/vmlinuz', '/boot/x86_64/loader/linux'):
        subprocess.run(['xorriso', '-osirrox', 'on', '-indev', str(iso), '-extract', src, str(tmp / 'vmlinuz')], capture_output=True)
        if (tmp / 'vmlinuz').exists():
            break
    for src in ('/images/pxeboot/initrd.img', '/boot/x86_64/loader/initrd'):
        subprocess.run(['xorriso', '-osirrox', 'on', '-indev', str(iso), '-extract', src, str(tmp / 'initrd')], capture_output=True)
        if (tmp / 'initrd').exists():
            break
    if not (tmp / 'vmlinuz').exists() or not (tmp / 'initrd').exists():
        listing = subprocess.run(['xorriso', '-indev', str(iso), '-find', '/', '-maxdepth', '3'], capture_output=True, text=True).stdout
        (art / 'iso-listing.txt').write_text(listing)
        raise ErreurPilote('noyau/initrd introuvables dans l’ISO (voir iso-listing.txt)')


def construire_media(tmp, paquets, forcer_echec, saisie=False, admin=False):
    """ISO de scripts en lecture seule : invite.sh, éventuellement repo/, un drapeau d'échec
    et le drapeau de l'étape de saisie clavier/souris."""
    scripts = tmp / 'scripts'
    scripts.mkdir()
    shutil.copy(ICI / ('admin_reader_invite.sh' if admin else 'invite.sh'), scripts / 'invite.sh')
    if admin:
        shutil.copy(ICI / 'admin_gui_probe.py', scripts / 'admin_gui_probe.py')
        (scripts / 'ADMIN_FIXTURE').write_text('Synthetic permission fixture only\n')
    for aux in ('fenetres.py', 'connexions.py'):
        shutil.copy(ICI / aux, scripts / aux)
    if paquets:
        shutil.copytree(paquets, scripts / 'repo')
    if forcer_echec:
        (scripts / 'FORCER_ECHEC').write_text(forcer_echec + '\n')
    if saisie:
        (scripts / 'SAISIE').write_text(NOM_DOSSIER_SAISI + '\n')
    subprocess.run(['xorriso', '-as', 'mkisofs', '-V', 'TESTLAB', '-r', '-o', str(tmp / 'scripts.iso'), str(scripts)],
                   check=True, capture_output=True)
    shutil.rmtree(scripts)


def main(arguments=None):
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('--iso', required=True, type=Path)
    a.add_argument('--artefacts', required=True, type=Path)
    a.add_argument('--delai', type=int, default=1200)
    a.add_argument('--memoire', default='8G')
    a.add_argument('--paquets', type=Path, help='dossier du dépôt RPM hors ligne (repo/) ; sans lui, pas de scénario Mirivue')
    a.add_argument('--attendu', type=Path, help='JSON : commit, rpm_nevra, rpm_sha256 du RPM construit')
    a.add_argument('--forcer-echec', default='', choices=['', 'plasma'],
                   help='test négatif : sabote volontairement l’invité ; l’échec doit être détecté')
    a.add_argument('--selinux', choices=['enforcing', 'permissif'], default='enforcing')
    a.add_argument('--saisie', action='store_true',
                   help='prototype : clavier/souris injectés par QMP (tablette USB virtuelle) pour créer un dossier '
                        'dans Mirivue ; exige --paquets')
    a.add_argument('--admin', action='store_true', help='qualification isolée des refus administratifs')
    o = a.parse_args(arguments)
    if o.admin and (not o.paquets or not o.attendu or o.saisie or o.selinux!='enforcing' or o.forcer_echec):
        a.error('--admin nécessite RPM exact, SELinux enforcing, sans autre scénario')
    if o.saisie and not o.paquets:
        a.error('--saisie exige --paquets (il faut Mirivue installé)')
    art = o.artefacts
    art.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    rapport = {'delai_max_s': o.delai, 'selinux_demande': o.selinux, 'forcer_echec': o.forcer_echec or None,
               'scenario_mirivue': bool(o.paquets)}
    etat = {}

    def fin(code, motif):
        rapport.update(code=code, motif=motif, duree_s=round(time.time() - t0, 1))
        (art / 'rapport.json').write_text(json.dumps(rapport, indent=2, ensure_ascii=False))
        (art / 'resume.md').write_text(f'### VM Plasma — code {code}\n\n{motif}\n')
        print(f'[pilote] code {code} : {motif}', flush=True)
        sys.exit(code)

    if not os.access('/dev/kvm', os.R_OK | os.W_OK) or not shutil.which('qemu-system-x86_64'):
        fin(2, 'KVM ou QEMU indisponible : aucun essai (pas de repli sans accélération).')
    attendu = json.loads(o.attendu.read_text()) if o.attendu else {}
    rapport['attendu'] = attendu
    tmp = Path(os.environ.get('RUNNER_TEMP', '/tmp')) / f'plasma-vm-{os.getpid()}'
    tmp.mkdir(parents=True)
    captures, erreur_pilote, proc = [], None, None
    try:
        extraire_noyau(o.iso, tmp, art)
        info = subprocess.run(['xorriso', '-indev', str(o.iso), '-pvd_info'], capture_output=True, text=True)
        label = re.search(r'Volume Id\s*:\s*(\S+)', info.stdout + info.stderr)[1]
        rapport['iso_volume_id'] = label
        construire_media(tmp, o.paquets, o.forcer_echec, o.saisie, o.admin)
        append = (f'root=live:CDLABEL={label} rd.live.image rd.live.overlay.overlayfs=1 console=ttyS0,115200 '
                  + ('enforcing=0' if o.selinux == 'permissif' else 'enforcing=1'))
        serie = art / 'console-serie.log'
        qemu = ['qemu-system-x86_64', '-machine', 'q35,accel=kvm', '-cpu', 'host', '-smp', '4', '-m', o.memoire,
                '-kernel', str(tmp / 'vmlinuz'), '-initrd', str(tmp / 'initrd'), '-append', append,
                '-drive', f'file={o.iso},media=cdrom,readonly=on,if=none,id=live', '-device', 'ide-cd,drive=live,bus=ide.0',
                '-drive', f'file={tmp / "scripts.iso"},media=cdrom,readonly=on,if=none,id=scr', '-device', 'ide-cd,drive=scr,bus=ide.1',
                '-device', 'virtio-vga', '-display', 'none', '-nic', ('none' if o.admin else 'user,model=virtio-net-pci,restrict=on'),
                *(['-device', 'qemu-xhci', '-device', 'usb-tablet'] if o.saisie else []),
                '-serial', f'unix:{tmp / "serie.sock"},server=on,wait=off',
                '-qmp', f'unix:{tmp / "qmp.sock"},server=on,wait=off', '-no-reboot', '-name', 'testlab-plasma']
        (art / 'commande-qemu.txt').write_text(' '.join(qemu) + '\n')
        proc = subprocess.Popen(qemu, stderr=open(art / 'qemu-stderr.log', 'w'))
        console = Serie(tmp / 'serie.sock', serie, proc=proc)
        etat['console'] = console
        qmp = Qmp(tmp / 'qmp.sock', proc=proc)
        rang, derniere, faits, fini_a = 0, 0, set(), None
        while time.time() - t0 < o.delai:
            if proc.poll() is not None:
                break
            console.pomper()
            texte = nettoyer(console.texte)
            for jalon in (JALONS_ADMIN if o.admin else JALONS_CAPTURE + (('saisie-apres',) if o.saisie else ())):
                if f'TESTLAB-JALON {jalon}' in texte and jalon not in faits:
                    faits.add(jalon)
                    rang += 1
                    capturer(qmp, tmp, art, jalon, rang, t0, captures)
            if o.admin and 'TESTLAB-ATTENTE-LANCEMENT-LECTEUR' in texte and 'reader-launch' not in faits:
                faits.add('reader-launch')
                envoyer_touches(qmp, ['alt','f2'])
                time.sleep(2)
                taper_texte(qmp, 'bash /tmp/mirivueadminreader')
                rang += 1
                capturer(qmp, tmp, art, 'admin-reader-launch-command', rang, t0, captures)
                envoyer_touches(qmp, ['ret'])
                rapport['reader_launch_envoye']=True
            for key,marker,close in [('reader-click','TESTLAB-ATTENTE-LECTURE',False),('reader-close','TESTLAB-ATTENTE-FERMETURE-LECTEUR',True)]:
                if o.admin and marker in texte and key not in faits:
                    geometries=re.findall(r'TESTLAB-GEOM pid=\d+ (-?\d+) (-?\d+) (\d+) (\d+)',texte.split(marker)[0])
                    if not geometries: raise ErreurPilote('Géométrie KWin du lecteur absente')
                    x,y,w,h=map(int,geometries[-1])
                    if not (730<=w<=760 and 465<=h<=520 and x>=0 and y>=0 and x+w<=1280 and y+h<=800):
                        raise ErreurPilote(f'Géométrie inattendue du lecteur : {x,y,w,h}')
                    # Exact offsets of the approved idle capture; the host
                    # saves a screenshot before acting, and no password
                    # is entered in this run.
                    xx,yy=(x+w-112,y+h-28) if close else (x+87,y+166)
                    faits.add(key)
                    rang += 1
                    capturer(qmp, tmp, art, key+'-avant', rang, t0, captures)
                    cliquer_absolu(qmp, round(xx*32767/1280),round(yy*32767/800))
                    rapport[key+'_envoye']=True
            if o.admin and 'TESTLAB-ATTENTE-REFUS-POLKIT' in texte and 'admin-refus' not in faits:
                # Guest has positively identified the real agent window.
                # Escape rejects authentication; no password is supplied.
                faits.add('admin-refus')
                envoyer_touches(qmp, ['esc'])
                rapport['admin_refus_envoye']=True
            if o.saisie and 'TESTLAB-ATTENTE-SAISIE' in texte and 'saisie' not in faits:
                # L'invité attend : capture « avant », puis injection (une seule fois).
                faits.add('saisie')
                rang += 1
                capturer(qmp, tmp, art, 'saisie-avant', rang, t0, captures)
                saisie_dossier(qmp)
                rapport['saisie_envoyee_a_s'] = round(time.time() - t0, 1)
            if 'TESTLAB-INVITE-FIN' in texte and 'fin' not in faits:
                faits.add('fin')
                fini_a = time.time()
            if fini_a is None and time.time() - derniere > 30:
                derniere = time.time()
                rang += 1
                capturer(qmp, tmp, art, 'periodique', rang, t0, captures)
            if fini_a and time.time() - fini_a > 20:
                break
            time.sleep(1)
    except Exception as exc:  # le rapport doit toujours exister
        erreur_pilote = f'{type(exc).__name__}: {exc}'
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            rapport['qemu_code_retour'] = proc.returncode
        shutil.rmtree(tmp, ignore_errors=True)  # invité jetable : tout est effacé
    console = etat.get('console')
    texte = nettoyer((art / 'console-serie.log').read_text(errors='replace')) if (art / 'console-serie.log').exists() else ''
    rapport['jalons_s'] = console.jalons if console else {}
    rapport['console_octets'] = len(texte)
    rapport['captures'] = captures
    rapport['captures_valides'] = sum(1 for c in captures if c['valide'])
    if erreur_pilote:
        rapport['erreur_pilote'] = erreur_pilote
    if 'TESTLAB-INVITE-FIN' not in texte:
        fin(3, f'invité muet ou délai dépassé après {round(time.time() - t0)} s (marqueur final absent ; '
               f'voir console-serie.log et captures)' + (f' ; erreur pilote : {erreur_pilote}' if erreur_pilote else ''))
    mesures = analyser(texte)
    rapport['mesures'] = mesures
    if o.admin:
        erreurs = verdict_session(mesures)+verdict_captures(captures,JALONS_ADMIN)
        values={'selinux':'Enforcing','rpm_sha256_media':attendu.get('rpm_sha256'),
                'mirivue_nevra':attendu.get('rpm_nevra'),'admin_reseau':'lo',
                'reader_native_window':'oui','reader_nonroot':'oui',
                'reader_idle_no_auth':'oui','reader_no_path_persisted':'oui','reader_desktop_launch':'oui',
                'reader_polkit':'oui','reader_cancelled':'oui','reader_cancel_no_auth':'oui','reader_close_normal':'oui',
                'admin_fixture_unchanged':'oui','admin_exit':'0'}
        for key,value in values.items():
            if not value or mesures.get(key)!=value:
                erreurs.append(f'{key}={mesures.get(key)!r}, attendu {value!r}')

        for sent in ('reader_launch_envoye','reader-click_envoye','admin_refus_envoye','reader-close_envoye'):
            if not rapport.get(sent): erreurs.append(f'Action QMP absente : {sent}')
    else:
        erreurs = verdict(mesures, attendu, mirivue=bool(o.paquets), selinux=o.selinux, captures=captures, saisie=o.saisie)
    if o.saisie and 'saisie_envoyee_a_s' not in rapport:
        erreurs.append('la saisie clavier/souris n’a jamais été envoyée (marqueur d’attente absent)')
    rapport['erreurs'] = erreurs
    if erreurs:
        fin(1, 'preuves insuffisantes : ' + '; '.join(erreurs))
    if o.admin:
        fin(0,'Lecteur administratif réel : démarrage inactif, demande volontaire, annulation et fermeture.')
    fin(0, 'session Plasma Wayland réelle' + (', RPM Mirivue installé hors ligne, fenêtre Wayland native et interaction D-Bus prouvés'
                                              if o.paquets else '') + ' (voir rapport.json)')


if __name__ == '__main__':
    main()
