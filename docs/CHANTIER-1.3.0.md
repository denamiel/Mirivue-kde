# Mirivue KDE 1.3.0 — chantier de développement (testing uniquement)

Base : sources exactes de la 1.2.0 RC2, promues après qualification dans la PR nº 43. Cette branche ne doit pas être fusionnée dans main ou publication avant une décision de stabilisation distincte.

## Étapes et critères d'acceptation

1. **Inventaires ponctuels** : KIO::listDir indépendant et progressif, sans lister persistant ni surveillance pour les demandes sans abonnement. Vérifier fichiers cachés, .hidden, liens cassés, espaces terminaux, annulation et concurrence. (Changement initial à valider.)
2. **Événements KCoreDirLister** : transporter et appliquer les créations, suppressions et paires de rafraîchissement, en conservant les identités exactes, la sélection, la visibilité par panneau et les métadonnées. Invalidations complètes en cas de perte d'événement, changement .hidden, redirection, rupture de service ou incohérence. Tester les modifications simultanées et les notifications pendant les chargements.
3. **Surveillance** : supprimer la surveillance Qt redondante seulement lorsqu'un abonnement KIO fiable est établi pour le même dossier ; conserver le secours en mode récursif, panne/redémarrage et phases de transition. Mesurer les abonnements et inventaires redondants ; aucune mutation perdue.
4. **Arborescence** : évaluer KDirModel et KDirSortFilterProxyModel natifs, synchronisation panneau/arbre, expansion paresseuse, visibilité et navigation distante, sans modifier la sémantique du panneau de fichiers.
5. **Taille et recherche distantes** : évaluer KIO::directorySize et KIO::listRecursive sur protocoles supportés ; annulation, erreurs, délais, doublons, liens, filtrage des arbres cachés, confidentialité des URL et aucun blocage du fil graphique. Préserver les secours dans les cas non pris en charge.
6. **Mesures reproductibles** : comparer avec la 1.2.0 stable sur dossiers 1 000, 10 000, 50 000 entrées, deux panneaux, SMB/SFTP locaux isolés, latence première page et inventaire complet, mémoire, débit, événements et exactitude. Documenter matériel/versions et limites (pas d'essais sur ordinateurs personnels).

## Circuit de livraison

- Rebaser ou réconcilier la branche avec la 1.2.0 stable exacte après publication ; jamais de contournement de protection.
- Donner à la préversion une identité cohérente (application, Python, AppStream, RPM, Debian, Arch), RPM Version 1.3.0 et Release 0.x permettant la progression puis le passage à la stable. Vérifier que les gardes stables refusent la préversion.
- Valider les tests natifs, graphiques et réseau, Fedora 44/45, puis la qualification complète ; ne publier les RPM signés que dans pdenams/Mirivue-kde-testing. Ne modifier ni main, ni publication, ni le dépôt stable COPR ou Pacman, ni Mirivue GNOME.
- Documenter exactement la version, les résultats et les limitations ; ne qualifier aucune étape de terminée avant les mesures et tests correspondants.
