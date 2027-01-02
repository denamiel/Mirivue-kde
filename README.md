# Mirivue KDE

Gestionnaire de fichiers multimédia à deux panneaux pour KDE Plasma.
Version stable publiée : **[1.3.0](https://github.com/denamiel/Mirivue-kde/releases/tag/v1.3.0)**, disponible sur Fedora 44/45, Arch Linux, CachyOS et Kubuntu 26.04 (64 bits). Voir [la qualification finale](docs/QUALIFICATION-1.3.0-FINALE.md). Les commandes de sélection du menu Édition agissent sur le panneau actif, sans perturber les raccourcis ni les champs de saisie.

En vue scindée, Ctrl+H change la visibilité des fichiers cachés dans le panneau actif. Les autres panneaux conservent leur choix pendant la navigation. Les styles propres à un dossier restent prioritaires lorsqu’ils sont activés. Les nouveaux panneaux utilisent la dernière préférence commune, sous réserve du masquage au démarrage.

Les dossiers ordinaires sont chargés par lots via un service KIO persistant. Une fois les entrées reçues, Ctrl+H ne relance aucun inventaire. Les recherches et parcours récursifs continuent à recalculer leur périmètre.

Le lanceur évite les conflits entre un PySide6 installé dans le dossier utilisateur et les bibliothèques Qt de KDE.
La disponibilité des paquets dépend des publications réussies dans les dépôts ci-dessous.

La portée des contrôles et leurs limites sont décrites dans [la qualification de la version 1.0](docs/VALIDATION-1.0.md).

## Installer sur Kubuntu 26.04 (64 bits)

1. [Téléchargez `mirivue-kde_1.3.0-1_amd64.deb`](https://github.com/denamiel/Mirivue-kde/releases/download/kubuntu-26.04-deb-v1.3.0-1/mirivue-kde_1.3.0-1_amd64.deb).
2. Ouvrez un terminal dans le dossier qui contient le fichier, puis exécutez :

   ```bash
   sudo apt install ./mirivue-kde_1.3.0-1_amd64.deb
   ```

3. Lancez **Mirivue KDE** depuis le menu des applications ou avec `mirivue-kde`.

Pour mettre à jour, téléchargez le nouveau `.deb` depuis les [Releases GitHub](https://github.com/denamiel/Mirivue-kde/releases) et installez-le de la même façon. La [page de publication du paquet](https://github.com/denamiel/Mirivue-kde/releases/tag/kubuntu-26.04-deb-v1.3.0-1) contient aussi sa somme SHA-256.

Ce paquet exige KIO 6.21 ou une version ultérieure. Debian 13 fournit une version de KIO trop ancienne pour ce paquet.

## Installer sur Fedora 44 / 45 x86_64

Les RPM stables sont disponibles dans le [dépôt COPR commun pdenams/applications](https://copr.fedorainfracloud.org/coprs/pdenams/applications/) (Fedora 44 et 45 x86_64).

```bash
sudo dnf copr enable pdenams/applications
sudo dnf install mirivue-kde
```

Si Mirivue est déjà installé sur Fedora, suivez le [guide de migration Fedora / COPR](https://github.com/denamiel/Mirivue/blob/main/FEDORA.md). Le dépôt historique reste disponible pendant la transition ; les dépôts testing individuels restent distincts.

Lancez **Mirivue KDE** depuis le menu des applications ou avec `mirivue-kde`.
Pour mettre à jour, utilisez votre gestionnaire de mises à jour ou :

```bash
sudo dnf upgrade --refresh mirivue-kde
```

COPR est un dépôt communautaire distinct des dépôts officiels Fedora.
Les versions de Fedora et architectures réellement disponibles sont celles
des constructions réussies du projet COPR.

## Installer sur CachyOS / Arch Linux x86_64

Le [dépôt Pacman signé Mirivue](https://github.com/denamiel/mirivue-arch)
distribue les éditions KDE et GNOME dans deux paquets indépendants.

Suivez une seule fois son [guide d'installation](https://github.com/denamiel/mirivue-arch#installation-sur-arch--cachyos-x86_64)
pour vérifier la clé publique et ajouter le dépôt à `/etc/pacman.conf`.
Puis :

```bash
sudo pacman -Syu mirivue-kde
```

Les mises à jour suivantes sont incluses dans `sudo pacman -Syu`.
Aucune connexion GitHub ni clé privée n'est nécessaire sur l'ordinateur client.
L'installation depuis un artefact Actions avec `pacman -U` reste possible,
mais ne configure pas à elle seule les mises à jour.
Voir [le guide de conditionnement](packaging/README.md).

Les copies et déplacements ordinaires utilisent **KIO**, y compris les opérations locales.
Par mesure de protection provisoire, un déplacement entre volumes ou sur un montage dont l’identité ne peut être confirmée propose une copie explicite, sans suppression automatique de la source. Cela inclut NTFS-3G/FUSE, même sur un seul volume ; les déplacements sur un même montage local confirmé (notamment EXT4 et NTFS3) restent natifs. Vérifiez la copie avant toute suppression manuelle. Ne modifiez pas les montages pendant un transfert.
Le remplacement et la fusion de dossiers à risque sont temporairement bloqués : conserver les deux, renommer, ignorer ou annuler restent possibles. [Portée et limites des protections](docs/audit-kio-integrity.md).
Il n’existe pas de reprise automatique par un second moteur en cas d’échec.
Les contrôles SHA-256 des tests vérifient leurs résultats ; ils ne sont pas
une vérification intégrale ajoutée à chaque transfert utilisateur.

Le collage de texte ou d’image utilise le dialogue natif KDE. En cas de conflit,
le fichier existant est conservé : renommez le nouveau fichier ou annulez. Le collage protégé refuse les destinations ne prenant pas en charge la publication atomique sans remplacement.

## Fonctions

- Navigation à deux panneaux et opérations natives KDE/KIO.
- Aperçus d'images, audio, vidéo et PDF.
- Informations et analyse multimédia.
- Recherche récursive et gestion d'archives.

La lecture des médias dépend aussi des codecs installés.

## Retours et problèmes

Ouvrez une [Issue](https://github.com/denamiel/Mirivue-kde/issues) en indiquant
la version de Mirivue, le système, le bureau, les étapes de reproduction et le
résultat attendu. Retirez les données personnelles des captures et journaux.

## Sources, validation et publication

Le dépôt contient les sources Python et C++, les tests et le conditionnement.
L'import initial provenait de la RC195 ; ce repère est historique et ne désigne
pas la version actuelle. Les anciens rapports par RC conservent leurs résultats
et leurs limites ; ils ne constituent pas les instructions d'installation actuelles.

Les [outils Fedora](packaging/fedora/README.md) et le
[circuit de publication COPR](packaging/fedora/PUBLICATION.md) décrivent la préparation contrôlée du SRPM et la ref `publication-commun`. Le suivi Pacman utilise, lui, les commits de `main`
ayant réussi le workflow Arch requis ; il ne dépend pas de cette branche COPR.
Un tag ou une modification locale ne met pas directement à jour les ordinateurs.
Pour Fedora, la fusion d’une nouvelle version dans `main` suivie des contrôles du même commit permet de préparer un SRPM pour soumission explicite dans le dépôt commun. Une fusion sans augmentation de version ne republie aucun paquet
([publication contrôlée](docs/PUBLICATION-CONTROLEE.md)).

Les constructions Arch et les essais hors écran ne remplacent pas une validation
dans une session Plasma réelle. Les résultats d'une ancienne RC ne sont pas
présentés comme les résultats de la version actuelle.

## Licences

La distribution combinée est sous **GPL-3.0-or-later**. Les parties originales
identifiées sous MIT conservent cette permission. Les composants Dolphin
conservent leurs auteurs et licences, notamment GPL-2.0-or-later et BSD-2-Clause.
Les métadonnées AppStream sont sous CC0-1.0.

Voir [LICENSE](LICENSE), [LICENCES-TIERS.md](LICENCES-TIERS.md), les dossiers
`LICENSES/` et les notices adjacentes. Les preuves KDE sont dans
`packaging/preuves-kde/`.

Projet porté par denamiel. Les auteurs tiers sont crédités dans leurs
fichiers et notices.

## Documentation installée

Les paquets contenant la révision documentaire installent les guides dans
`/usr/share/doc/mirivue-kde/`, en conservant leurs sous-dossiers.
Le contenu copié est comparé aux sources pendant le conditionnement.
La révision RPM `0.196.beta1.3` correspond à une ancienne livraison documentaire. Une mise à jour du dépôt GitHub
seul ne remplace pas les documents d'un paquet déjà installé.
