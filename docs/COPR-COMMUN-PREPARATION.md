# Circuit COPR commun — préparation

Le dépôt stable commun pdenams/applications contient les RPM KDE 1.3.0-4 et GNOME 1.0.8-3 déjà qualifiés. Le circuit historique reste intact pendant cette préparation. Ce changement ne publie aucune révision.

Le nouveau circuit KDE utilise une ref dédiée `publication-commun` (distincte de `publication`, qui reste en place pour les anciennes sources). Le job ne peut avancer cette ref que sur le commit testé toujours en tête de main, après tous les contrôles historiques, si la version RPM augmente strictement au-delà de la ref **et** de l'historique du paquet exact dans le projet commun. Le plan est désactivé tant que `COPR_COMMON_ENABLED` n'est pas explicitement égal à `true`. Une valeur absente ne permet ni écriture, ni publication. Le garde est relu sous le verrou juste avant le push.

Après qualification, préparer la ref sans déclencheur, régler le paquet SCM commun en mode reconstruction automatique désactivée, contrôler l'intégration et l'absence de build parasite. Activer le webhook et l'option uniquement lorsque les conditions ont été vérifiées. Ne pas écrire, déplacer ou partager l'URL privée du webhook dans les logs ou la documentation. Ne modifier ni les branches testing ni les anciens paquets. Le premier nouveau paquet ne devra être publié que lors d'une vraie nouvelle version/révision autorisée.

Lors d'un blocage, laisser les paquets existants disponibles. Une révision identique, inférieure, une RC, un build actif, une réponse API incomplète ou une identité de paquet ambiguë interdisent la publication. La vérification finale du véritable SRPM et des deux chroots doit rester obligatoire.
