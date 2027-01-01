# Mirivue KDE 1.3.0 — chantier de développement (testing uniquement)

Base : sources exactes de la 1.2.0 RC2, promues après qualification dans la PR nº 43. Cette branche ne doit pas être fusionnée dans main ou publication avant une décision de stabilisation distincte.

## Étapes et critères d'acceptation

1. **Inventaires ponctuels** : KIO::listDir indépendant et progressif, sans lister persistant ni surveillance pour les demandes sans abonnement. Vérifier fichiers cachés, .hidden, liens cassés, espaces terminaux, annulation et concurrence. (Validé Fedora et Arch, trois passes intégrales.)
2. **Événements KCoreDirLister** : transporter et appliquer les créations, suppressions et paires de rafraîchissement, en conservant les identités exactes, la sélection, la visibilité par panneau et les métadonnées. Invalidations complètes en cas de perte d'événement, changement .hidden, redirection, rupture de service ou incohérence. Tester les modifications simultanées et les notifications pendant les chargements.
3. **Surveillance** : supprimer la surveillance Qt redondante seulement lorsqu'un abonnement KIO fiable est établi pour le même dossier ; conserver le secours en mode récursif, panne/redémarrage et phases de transition. Mesurer les abonnements et inventaires redondants ; aucune mutation perdue.
4. **Arborescence** : évaluer KDirModel et KDirSortFilterProxyModel natifs, synchronisation panneau/arbre, expansion paresseuse, visibilité et navigation distante, sans modifier la sémantique du panneau de fichiers.
5. **Taille et recherche distantes** : évaluer KIO::directorySize et KIO::listRecursive sur protocoles supportés ; annulation, erreurs, délais, doublons, liens, filtrage des arbres cachés, confidentialité des URL et aucun blocage du fil graphique. Préserver les secours dans les cas non pris en charge.
6. **Mesures reproductibles** : comparer avec la 1.2.0 stable sur dossiers 1 000, 10 000, 50 000 entrées, deux panneaux, SMB/SFTP locaux isolés, latence première page et inventaire complet, mémoire, débit, événements et exactitude. Documenter matériel/versions et limites (pas d'essais sur ordinateurs personnels).

## Circuit de livraison

- Rebaser ou réconcilier la branche avec la 1.2.0 stable exacte après publication ; jamais de contournement de protection.
- Donner à la préversion une identité cohérente (application, Python, AppStream, RPM, Debian, Arch), RPM Version 1.3.0 et Release 0.x permettant la progression puis le passage à la stable. Vérifier que les gardes stables refusent la préversion.
- Valider les tests natifs, graphiques et réseau, Fedora 44/45, puis la qualification complète ; ne publier les RPM signés que dans pdenams/Mirivue-kde-testing, uniquement Fedora 45 x86_64 pour les préversions (décision du 24 décembre). Fedora 44 reste pris en charge dans le circuit stable jusqu’à sa fin de support officielle. Ne modifier ni main, ni publication, ni le dépôt stable COPR ou Pacman, ni Mirivue GNOME.
- Documenter exactement la version, les résultats et les limitations ; ne qualifier aucune étape de terminée avant les mesures et tests correspondants.

Étape 2 (premier lot, à valider) : le protocole natif transmet les ajouts, suppressions et paires de rafraîchissement. Python conserve une file bornée par abonnement et invalide en cas de perte connue, lot incorrect ou saturation. Le comportement graphique de secours est conservé jusqu’à validation de l’application incrémentale des événements.

Les contrôles Fedora (dont les trois passes de qualification) et Arch du
protocole détaillé ont réussi. Deuxième lot : les événements SMB/SFTP portant
sur des enfants directs sont validés contre l'inventaire avant toute mutation ;
les ajouts et suppressions sont traités sans réinitialiser le modèle, et un
rafraîchissement de même identité conserve les indices et la sélection. Les
cas ambigus, les changements de nom ou de visibilité et les données enrichies
conservent le chemin de secours. Le transport des événements est drainé
atomiquement pour tous les emplacements. Les mesures sur serveurs SMB/SFTP restent à réaliser et valider.

Troisième lot : les événements locaux indiquent les seuls chemins à
réexaminer hors du fil graphique, une fois un inventaire de référence obtenu.
Le recalcul des signatures conserve les liens cassés et les noms exacts ;
un changement de .hidden ou une notification générique prévaut et déclenche
l'inventaire complet du dossier concerné. Le QFileSystemWatcher de secours
reste actif dans cette étape. Tests ciblés sur instantané et intégration
graphique ajoutés ; validation native et mesures comparatives encore requises.

Étape 3 (en validation) : KIO annonce explicitement la disponibilité de
l'abonnement local après la fin de l'inventaire initial et de la garde de
démarrage. Python ne retire le QFileSystemWatcher du dossier que lorsque
tous les panneaux concernés disposent d'un inventaire complet et d'un
abonnement prêt. Le secours demeure pour la recherche, le mode récursif,
les alias et en cas de perte du service ; un fichier .hidden existant
conserve une surveillance ciblée pour ses modifications en place. Les
instantanés de référence restent attachés aux dossiers visibles, même sans
surveillance Qt. Tests ajout/suppression/renommage, politique .hidden et
redémarrage avec deux panneaux ; ne considérer l'étape achevée qu'après la
qualification native complète.

Le premier test de qualification sans watcher Qt a détecté un renommage
externe non réconcilié dans deux panneaux. Le correctif observe le signal
`dirty` du singleton KDirWatch déjà utilisé par KCoreDirLister (aucune
surveillance additionnelle). L'état prêt exige aussi que le dossier soit
effectivement surveillé par KDirWatch. Un événement de changement de
composition du répertoire impose un instantané de vérification, sans perdre
les notifications détaillées ; les deux panneaux restent incrémentaux
pour l'application des différences. Les notifications détaillées de
métadonnées restent ciblées. Cette prudence évite de déduire une liste
exhaustive de changements d'un lot incomplet. API : https://api.kde.org/kdirwatch.html

La correction a passé les trois qualifications Fedora (883 tests chacune,
aucun échec), ainsi que les contrôles Arch et Ubuntu. Les scénarios réels
dans deux panneaux et après redémarrage du service KIO réussissent.

Étape 4 (en qualification) : réutilisation de KDirModel et
KDirSortFilterProxyModel, API publiques KF6, plutôt que réécriture du tri
naturel et de l'inventaire des dossiers. Le modèle est chargé à la première
ouverture de F7 ; l'expansion du chemin actif est asynchrone et filtrée
selon la visibilité du panneau actif. Les changements de panneau en
arrière-plan n'ouvrent pas de branche dans l'arbre. Le QFileSystemModel reste
un secours hors session native. L'arbre était local : les montages réseau
et les URL distantes ne sont pas ouverts automatiquement par ce panneau,
pour éviter une seconde authentification ; l'extension distante doit être
qualifiée séparément. Test du vrai panneau F7 en session graphique :
modèles KDE, sélection, expansion, fichiers exclus, masquage, mutation
externe et navigation exacte. API :
https://api.kde.org/kdirmodel.html
https://api.kde.org/kdirsortfilterproxymodel.html

L'étape 4 est validée : trois passes de 883 tests sans échec, et le véritable
panneau F7 sous Kubuntu vérifie modèles natifs, expansion, filtres, renommage
externe et navigation. Fedora et Arch valident aussi les paquets.

Étape 5 (en qualification) : KIO::listRecursive assure le parcours natif
SMB/SFTP sans suivre les liens vers les dossiers, avec un seul travail
multiplexé par recherche. Les identités et noms terminaux sont vérifiés
avant publication et la colonne Emplacement conserve le parent relatif.
Les protocoles spéciaux et file:// conservent leur chemin éprouvé, notamment
pour la politique locale .hidden. La taille distante somme les octets
des fichiers (hors liens), le comptage reste un inventaire direct ; les
deux s'exécutent hors interface, avec annulation et indicateur partiel.
KIO::directorySize a été étudié : son sous-job KIO::listRecursive peut
émettre subError sans erreur du job parent ; DirectorySizeJob ne relaie
pas ce signal. On préfère donc la même API native de parcours et ses
erreurs explicites à deux parcours (ou une taille faussement complète).
Documentation :
https://github.com/KDE/kio/blob/master/src/core/listjob.cpp
https://github.com/KDE/kio/blob/master/src/core/directorysizejob.cpp
Le banc Kubuntu utilise des serveurs SMB et SFTP de boucle locale pour
vérifier les noms, dossiers cachés, liens, tailles, annulation et résultats
partiels. Aucun essai ni accès réseau sur les ordinateurs de denamiel.

Étape 5 validée sur Fedora (trois passes de 885 tests), Arch et Kubuntu :
les scénarios réels SMB/SFTP vérifient recherche, taille, nombre, annulation
et maintien du service ; le SFTP vérifie aussi le retour d'un résultat
partiel en présence d'un dossier interdit.

Étape 6 : le workflow « Mesures comparatives KIO 1.2.0 et 1.3.0 » compile
les deux versions natives dans le même conteneur Fedora 45. Le témoin est
le commit stable exact 30d7c281af45fc3ee82796f77bf6cffe81740fb7 ; le candidat
est le SHA de la branche évaluée. Les entrées sont synthétiques (1 000,
10 000, 50 000), deux inventaires concurrents sont soumis au même service
dans le cas double panneau, et les serveurs réseau SMB/SFTP écoutent
uniquement la boucle locale (1 024 fichiers dans 16 dossiers).
Trois essais par scénario et par version, en alternant l'ordre, avec
vérification de l'exactitude des noms et du nombre de résultats. L'artefact
JSON contient les observations individuelles, médianes de délai au premier
lot, de durée totale et de VmHWM du processus assistant KIO (pas de mesure
mémoire globale des workers KDE, ni de rendu d'une fenêtre). Les caches du
système ne sont pas purgés artificiellement ; aucun débit réel d'un NAS
distant n'est simulé. Un échec du témoin est rapporté, un échec du candidat
fait échouer le banc. Les temps ne sont pas des seuils de réussite.


Mesures initiales réussies sur 82e7ca5 (run 51504175955, seconde tentative) :
pour 50 000 entrées, un inventaire passe de 714 à 565 ms et de 78 616 à
41 544 KiB de mémoire maximale du processus assistant (-47 %), deux de
1 204 à 1 095 ms et de 92 516 à 59 540 KiB (-36 %). Premier lot proche
de 31 ms dans les deux versions. Les mesures précédentes présentaient
un temps total plus variable, notamment à deux panneaux. En réseau
local isolé, SMB 1 024 fichiers 221→251 ms et SFTP 122→173 ms :
le nombre de demandes de parcours passe de 17 à une, mais aucun gain
de temps réseau n'est démontré. Les deux versions rendent exactement les
mêmes résultats. Ces mesures n'incluent ni les workers externes ni le
rendu graphique. Les artefacts de chaque exécution restent la référence.

Une répétition du vrai glisser-déposer Wayland a révélé une course de
fermeture : une notification de tâche détruite, le rappel de fin de
lecture des métadonnées et le rafraîchissement différé des icônes
essayaient d'utiliser des objets Qt déjà détruits. Les rappels liés à
la fenêtre utilisent désormais son contexte Qt et vérifient leur
durée de vie ; des tests couvrent les notifications tardives.
