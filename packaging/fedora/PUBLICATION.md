# Publication Fedora / COPR de Mirivue KDE

## Références de version

Version stable distribuée : **1.3.0-4** dans le [dépôt COPR commun](https://copr.fedorainfracloud.org/coprs/pdenams/applications/build/11649197/), Fedora 44 et 45 x86_64. Le [dépôt historique](https://copr.fedorainfracloud.org/coprs/pdenams/Mirivue-kde/build/11649200/) propose 1.3.0-2.1 ; ses paquets et les paquets du dépôt commun ont été vérifiés avec leurs signatures. Suivre le [guide de migration](https://github.com/denamiel/Mirivue/blob/main/FEDORA.md). La prochaine révision Fedora de la même version devra être strictement supérieure à 4. Le circuit de préparation commun a été qualifié et intégré ; il reste désactivé tant que la variable d'activation n'est pas explicitement définie. La publication du 31 décembre 2026 a également été qualifiée sur Arch/CachyOS et Kubuntu 26.04. Les deux plans automatiques
refusent toujours les préversions, même si un seul marqueur reste en développement.
La RC2 a été distribuée séparément dans COPR Mirivue-kde-testing.
Les révisions précédentes `0.196.beta1.1` et `0.196.beta1.2` sont historiques.
Historiquement, la révision 3 a ajouté les guides corrigés sous `/usr/share/doc/mirivue-kde/`
et permet leur distribution par une mise à jour DNF.
Lire [mirivue-kde.spec](mirivue-kde.spec) pour la valeur à construire.

La politique de dépendances conserve Python >= 3.11 sans borne supérieure spéculative.
L’installateur et les métadonnées Python suivent cette même politique.
Les contrôles testent le Python minimal et le dernier Python stable, puis
construisent et lancent les RPM Fedora 44/45. Ils sont relancés chaque semaine.
Rawhide est un contrôle expérimental sans publication de paquet ; il ne remplace
pas la validation d’une nouvelle Fedora stable. Attendre la réussite des cibles
stables et de COPR avant de considérer le correctif comme distribué.

Conserver un ordre RPM croissant pour les prochaines bêtas et révisions de
conditionnement. La version stable utilisera une Release adaptée à la série
stable ; vérifier son ordre avec RPM avant publication. Une correction de
documentation seule ne nécessite pas de changer la version de l'application.

## Circuit commun

Le dépôt commun pdenams/applications conserve une source de type upload ; le webhook de reconstruction automatique n’est pas utilisé. Le dépôt historique et ses paquets restent disponibles. La branche historique `publication` n’est plus avancée par le circuit commun.

Le workflow ne prépare un SRPM que pour le commit exact de main après les contrôles requis, si la version RPM stable est strictement supérieure au plancher réel du projet commun et si `COPR_COMMON_ENABLED=true`. La ref `publication-commun` représente le point de départ de migration ou le dernier commit dont les paquets ont été vérifiés. L’artefact contient un manifeste et les empreintes des fichiers. Sa création ne soumet aucun build.

Après vérification de l’artefact et du plancher, une soumission explicite est effectuée dans le projet commun, Fedora 44 et 45 x86_64, réseau désactivé. Les signatures des RPM et le contenu du SRPM sont vérifiés avant toute avancée de la ref. Voir [le circuit commun](../../docs/COPR-COMMUN-PREPARATION.md).
