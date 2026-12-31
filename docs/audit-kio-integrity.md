# Contre-expertise : candidat intégré Mirivue KDE

Trois protections complémentaires, sans changer les bibliothèques KDE :

- Les commandes de préparation de dossiers ne bloquent plus l’interface
  en attendant le service KIO ; l’annulation/rétablissement ne signale plus
  un succès si KDE rapporte une erreur, un refus ou l’absence de l’état natif
  attendu. Un déplacement laissant des sources locales signale un résultat
  incomplet tout en conservant l’historique natif.
- [Interruption de transfert local](audit-kio-recovery.md) : reçu durable,
  signalement « À vérifier » et aucune action automatique sur les données.
- [Protection conservatoire contre le remplacement](audit-kio-overwrite.md)
  et [collage protégé de texte/image](audit-kio-clipboard.md) : conserver les
  deux, ignorer ou annuler au lieu de risquer un écrasement. Le choix de
  fusion de dossiers est temporairement indisponible. Les transferts KIO
  sans conflit restent natifs ; seules les destinations de collage brut
  prenant en charge `renameat2(RENAME_NOREPLACE)` sont acceptées.

La nouvelle validation de l’intégrité KIO compile les sources du commit
soumis dans un conteneur Fedora 45 isolé, puis provoque les incidents sur
fichiers jetables : arrêt du processus en cours de déplacement suivi du
redémarrage d’une session Qt, saturation après démarrage du transfert,
conflit de presse-papiers créé exactement avant la publication, et
annulation/rétablissement natifs. Elle complète les tests graphiques,
les RPM Fedora et la qualification Wayland existants. La saturation
n’est exécutée que dans le `/dev/shm` privé et borné du conteneur CI.

Limites : pas de garantie transactionnelle des transferts KIO en général,
ni d’assurance sur les opérations effectuées par un logiciel tiers ou sur
tous les protocoles distants. Un journal ne remplace pas une sauvegarde.
Il faut une correction amont de KIO et requalifier le remplacement avant
sa réactivation. Les candidats ne constituent pas une publication.

## Seconde contre-expertise, 29 décembre 2026

- Reproduction indépendante du conflit ignoré : [Fedora 45 / KIO 6.33](https://github.com/denamiel/Mirivue-kde/actions/runs/52408399013/job/162114049645). `native_ok=1` pour le fichier et le dossier ignorés, alors que seule la copie ordinaire est effective. Le résultat exporté doit être partiel ; l’historique natif de la sous-opération réussie reste valide. Aucun compte d’éléments ignorés n’est inventé après « Ignorer tout ». Les extractions partielles ou non confirmées n’autorisent jamais la mise à la corbeille de l’archive.
- Un reçu est écarté après un refus explicite avant démarrage, ou après une annulation/ignorance confirmée d’un seul conflit de fichiers réguliers avec les deux identités et les métadonnées des répertoires parents inchangées. Ce contrôle ne dispense jamais du reçu en cas d’arrêt brutal, de dossiers, de mutation, ou de résultat inconnu.
- Ces corrections ont été préparées dans 1.3.0-rc.3 et portées dans 1.2.1. Le candidat final les conserve ; aucune publication avant qualification et accord. Le lien Debian/Kubuntu reste celui du dernier paquet réellement publié.

### Protection provisoire des déplacements entre volumes (29 décembre)

Un essai natif indépendant de KIO 6.33 a reproduit la perte d'une
modification concurrente de la source lors d'un déplacement entre volumes.
Le garde-fou approuvé conserve la source : un déplacement non reconnu comme
local sur le même montage est refusé avant écriture ; Mirivue propose alors
une opération distincte de copie, explicitement confirmée, sans effacement
automatique de l'original. Les chemins distants et les montages indéterminés
sont traités prudemment. La copie a son propre historique natif, sans
confirmation trompeuse de déplacement. Vérifier la copie avant toute
suppression manuelle ; il ne s'agit pas d'un instantané de fichiers ouverts.

Les volumes NTFS3 (pilote du noyau) sont acceptés si le montage est établi.
Les essais réels sous Ubuntu 26.04 ont montré que NTFS-3G (montage
FUSE/fuseblk) ne permettait pas cette vérification fiable via la résolution
en cache. Par prudence, tous les montages FUSE, y compris NTFS-3G, sont
traités comme indéterminés : même sur un seul disque NTFS-3G, Mirivue
propose une copie explicite et conserve l'original. Les déplacements
sur EXT4 et NTFS3 confirmés restent natifs. Il ne faut pas changer de pilote
simplement pour contourner ce garde-fou.

La comparaison utilise les identifiants de montage et de périphérique,
y compris pour les montages bind et les liens symboliques. Elle ne constitue
pas une transaction sur le système de montage : éviter de démonter/remonter
un volume pendant un transfert. Ce garde-fou ne modifie pas KIO lui-même
ni Dolphin et ne couvre pas les opérations exécutées par un fournisseur
externe. Les tests de reproduction indépendants du KIO non protégé restent
distincts des essais de la nouvelle politique.
