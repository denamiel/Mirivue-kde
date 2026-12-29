# Transferts KIO interrompus : intégrité et reprise

Ce document distingue les garanties introduites dans Mirivue de celles qui
dépendent du système de fichiers et du moteur KDE KIO.

## Déplacement entre volumes

Le moteur KIO conserve ses mécanismes natifs : listes de fichiers, conflits,
dialogues KDE, progression, annulation et historique. Lors du déplacement
d'un dossier, il retire les dossiers sources avec `KIO::rmdir()`, donc sans
supprimer récursivement un nouvel élément inconnu. Il peut cependant retourner
un succès alors qu'un dossier source non vide est resté en place. Mirivue
signale ce cas comme un déplacement incomplet plutôt que comme un succès total.

Le diagnostic en conteneur Fedora 45, avec KIO 6.33.0-2, a tué le véritable
service natif en cours de déplacement entre deux systèmes de fichiers :
trois captures sur trois ont laissé la source de 48 Mio intacte (SHA-256
identique) mais une destination publique partielle de 256 Kio. Les données
n'ont pas été perdues dans ces trois tests, mais la destination ne doit pas
être prise pour un fichier complet.

Lors de six interruptions comparables d'un remplacement natif (copie et
déplacement), l'ancien fichier et la source sont restés intacts ; un fichier
`.part` est resté à côté. Une saturation détectée *avant* le transfert a
également conservé les deux fichiers. Ces constats ne garantissent pas la
sécurité de tous les remplacements sur tous les systèmes de fichiers,
notamment si le volume se remplit en cours de transfert. Ce défaut a ensuite
été reproduit et motive la [protection conservatoire](audit-kio-overwrite.md).

Preuves : [interruption réelle](https://github.com/denamiel/Mirivue-kde/actions/runs/52391997581/job/162058639114)
et [rejet pour volume plein](https://github.com/denamiel/Mirivue-kde/actions/runs/52392501672/job/162060343203).

## Journal de vérification local

Avant une copie ou un déplacement local traité par le moteur de transferts
de Mirivue (y compris les variantes avec nom imposé), un reçu privé est
écrit atomiquement et synchronisé sur disque. Il contient un identifiant
d'opération, l'identité de la session système, le type d'opération et
uniquement les chemins locaux des sources et destinations prévues.
Le reçu est conservé si l'opération n'a pas été confirmée.

Au redémarrage, une opération restante d'un processus qui ne peut plus
être identifié comme actif est affichée dans Opérations, avec la mention
« À vérifier ». Un avertissement invite à comparer les sources et
destinations. L'application ne reprend, ne déplace et ne supprime
automatiquement aucun fichier. Elle ne prétend pas que l'opération
a échoué entièrement : une partie peut avoir été effectuée.

Une opération encore active dans une autre instance n'est pas assimilée
à un plantage ; le PID, son instant de démarrage et le démarrage système
sont vérifiés. Les reçus malformés ou illisibles entraînent un avertissement.
Les reçus sont supprimés après confirmation native et vérification minimale
de présence des destinations (et de disparition des sources pour un
déplacement), ou sur effacement explicite de l'historique après demande de
vérification. La suppression d'un reçu ne touche aucun fichier utilisateur.

Le dossier est `${XDG_STATE_HOME:-$HOME/.local/state}/mirivue/unconfirmed-local-transfers`,
accessible seulement à l'utilisateur (mode 0700 ; reçus 0600). Le journal
reste local, sans télémétrie. Les URL distantes et identifiants de connexion
ne sont pas enregistrés. Cette protection ne couvre pas les transferts
distants ni les opérations prises directement en charge par un autre moteur
ou processus natif (par exemple un glisser-déposer géré intégralement par KDE).
Un dysfonctionnement du journal empêche le démarrage d'un transfert local
couvert plutôt que de promettre une vérification qui ne sera pas possible.

## Limite et solution native pérenne

Le journal est une mesure de vérification, pas une transaction de système
de fichiers. Il n'empêche pas un nom public partiel d'apparaître si le moteur
natif est arrêté brutalement. Aucun contrôle de la taille seule ne démontre
l'intégrité d'un contenu. Il ne faut donc pas conclure à l'atomicité totale
des transferts ni à la résistance universelle aux coupures électriques.

Dans [KIO 6.33](https://invent.kde.org/frameworks/kio/-/blob/v6.33.0/src/kioworkers/file/file_unix_copy.cpp),
la copie vers un nouveau nom utilise `ExistingDest::Refuse` et crée
directement le fichier final. Une correction minimale en amont serait
d'étendre la publication différée à un fichier temporaire privé voisin,
puis de publier avec une opération atomique sans remplacement d'un nom
créé entre-temps. Il faudrait conserver les métadonnées, les signaux de
progression, le comportement des liens physiques et systèmes de fichiers
spécifiques, et les enregistrements natifs de l'annulation.

Mirivue ne détourne pas les signaux de `FileUndoManager` : une copie vers
un nom temporaire suivie d'un renommage créerait une histoire d'annulation
erronée si elle était implémentée naïvement. Aucun moteur de copie
alternatif ni remplacement de la bibliothèque système KIO n'est proposé à
ce stade.
