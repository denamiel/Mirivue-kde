# Publication Fedora / COPR de Mirivue KDE

## Références de version

Version stable distribuée : **1.3.0-4** dans le [dépôt COPR commun](https://copr.fedorainfracloud.org/coprs/pdenams/applications/build/11649197/), Fedora 44 et 45 x86_64. Le [dépôt historique](https://copr.fedorainfracloud.org/coprs/pdenams/Mirivue-kde/build/11649200/) propose 1.3.0-2.1 ; ses paquets et les paquets du dépôt commun ont été vérifiés avec leurs signatures. Suivre le [guide de migration](https://github.com/denamiel/Mirivue/blob/main/FEDORA.md). La prochaine révision Fedora de la même version devra être strictement supérieure à 4. Le circuit automatique décrit ci-dessous reste celui du dépôt historique jusqu'à qualification et bascule du nouveau circuit. La publication du 31 décembre 2026 a également été qualifiée sur Arch/CachyOS et Kubuntu 26.04. Les deux plans automatiques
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

## Branche de publication

Le dépôt possède une branche `main` de développement et une branche
`publication` pour le circuit COPR décrit ici. Elles peuvent pointer sur des
commits différents. La présence d'un correctif sur `main` ne prouve pas qu'il
est déjà distribué sur Fedora.

Paramètres du circuit à contrôler dans COPR :

- Source SCM : Git.
- URL : `https://github.com/denamiel/Mirivue-kde.git`.
- Committish : `publication`.
- Sous-dossier : vide.
- Recette : `packaging/fedora/mirivue-kde.spec`.
- Méthode : `make srpm`, avec `.copr/Makefile` à la racine.
- Reconstruction automatique et webhook : limités au circuit de publication
  choisi, pour ne pas publier chaque modification de développement.

Le webhook et son activation sont des réglages externes : ce document ne
constitue pas une vérification de leur état. Les contrôler dans COPR et GitHub ;
ne jamais enregistrer l'URL secrète du webhook dans Git ou dans une conversation.

## Publication automatique après validation

La fusion d’une nouvelle version sur `main` déclenche la validation complète.
Une révision RPM strictement supérieure peut ensuite avancer `publication` et
lancer COPR, sans approbation supplémentaire. Une version égale ne publie rien ;
un retour à une version inférieure est refusé.

Le verrou de publication reste détenu jusqu’à la réussite de Fedora 44/45.
Le SRPM public est vérifié contre le commit Git validé avant la fin du job.
Lire [le circuit complet](../../docs/PUBLICATION-CONTROLEE.md).
