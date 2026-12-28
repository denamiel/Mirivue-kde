# Protection des fichiers existants lors des transferts KIO

## Défaut reproduit

KIO 6.33.0-2 sur Fedora 45 peut supprimer l'ancien fichier de destination
quand un volume se remplit *pendant* son remplacement. Dans un conteneur
jetable, une copie puis un déplacement de 32 Mio ont démarré vers un ancien
fichier de 8 Mio. Après apparition du fichier `.part`, le volume privé
de destination (64 Mio) a été saturé jusqu'à ne laisser que 2 Mio libres.
Dans les deux cas, l'ancien fichier et le fichier partiel ont disparu.
La source a conservé son empreinte SHA-256. Le moteur, qui attendait après
l'échec, a été arrêté après vingt secondes. Il s'agit d'une perte réelle
des anciennes données, pas d'une simple erreur de libellé.

[Journal de preuve](https://github.com/denamiel/Mirivue-kde/actions/runs/52393256207/job/162062906542).

Une saturation avant le transfert a conservé ces fichiers dans deux tests,
et six interruptions avant saturation ont laissé l'ancienne destination
et la source intactes. Un contrôle préalable de l'espace libre ne suffit
donc pas à prévenir la régression.

## Mesure conservatoire dans Mirivue

Les transferts de fichiers/dossiers continuent d'utiliser le moteur KDE
KIO, ses fenêtres natives de conflit, ses choix de renommage, son
historique d'annulation et sa progression Plasma. Le délégué de
confirmation du service Mirivue, de son outil compatible et des listes
d'emplacements/navigateur interdit temporairement les résultats qui
pourraient autoriser un écrasement ou une reprise de contenu non
confirmée. Il offre le renommage (conserver les deux), l'ignorance des
éléments concernés lorsque KIO le permet, et l'annulation.

Cette restriction volontaire concerne aussi les conflits de dossiers :
le choix de fusion présenté comme un écrasement peut autoriser plusieurs
opérations sur une arborescence. Elle est appliquée aux destinations
distantes par prudence, sans prétendre que le défaut du moteur local a
été reproduit sur chaque protocole distant. Les copies et déplacements
sans conflit ne changent pas.

Aucun fichier utilisateur n'est supprimé automatiquement pour contourner
le contrôle. Le remplacement peut être réexaminé une fois le correctif
amont testé. Les opérations prises intégralement en charge par un
logiciel tiers (Dolphin externe, extension de service, collage de données
brutes traité par l'API KIO Put) ne sont pas couvertes par ce garde-fou de
transfert CopyJob.

## Correction native à long terme

Dans [le moteur KIO 6.33](https://invent.kde.org/frameworks/kio/-/blob/v6.33.0/src/kioworkers/file/file_unix_copy.cpp),
la copie de remplacement vers un frère `.part` peut tenter de libérer
l'ancien fichier après un manque d'espace. Une correction conservatrice
dans KIO doit s'abstenir de supprimer l'ancien fichier même si cela
signifie retourner une erreur ENOSPC. Le problème de publication
partielle d'un nouveau fichier demanderait de conserver le nouveau
contenu sous un nom temporaire privé jusqu'à confirmation et publication
atomique sans remplacement.

Mirivue ne remplace pas KIO, ne modifie pas les bibliothèques système et
ne garantit pas l'atomicité générale des transferts. Les solutions
candidates sont à qualifier et soumettre à contre-expertise avant
publication.
