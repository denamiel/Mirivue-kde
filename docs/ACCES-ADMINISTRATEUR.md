# Accès aux dossiers protégés : conception et limites

Mirivue doit distinguer le refus de lecture du dossier vide. Le mode administrateur de Dolphin repose sur le worker KDE `admin://` et Polkit, avec un processus graphique non privilégié. Références officielles : [KIO Admin](https://github.com/KDE/kio-admin), [manuel Dolphin](https://docs.kde.org/stable_kf6/en/dolphin/dolphin/command-reference.html), [intégration de Dolphin](https://github.com/KDE/dolphin/blob/master/src/admin/workerintegration.cpp).

## Risque identifié dans l’intégration actuelle

Les URI classiques sont restaurables dans la session, les historiques et favoris. L’inventaire distant utilise un abonnement KCoreDirLister et peut relancer une liste automatiquement ; plusieurs opérations, glisser-déposer, propriétés, aperçus et recherche passent par des chemins KIO distincts. Réutiliser sans audit le schéma `admin` comme une URI distante permettrait de déclencher une demande d’authentification hors du geste explicite et éventuellement de conserver des chemins ou des résultats administratifs. Un simple remplacement `file:` → `admin:` dans le fil d’Ariane ne constitue donc pas une solution sûre.

## Première tranche expérimentale (pas de diffusion)

Afficher dans le panneau local refusé une indication, avec bouton d’ouverture **dans Dolphin** uniquement si KProtocolInfo connaît admin et Dolphin est disponible. Confirmation explicite renouvelée à chaque utilisation ; le helper construit une URL depuis le chemin local exact, sans shell ni élévation de Mirivue. Le gestionnaire par défaut n'est pas utilisé, pour éviter de rediriger la demande vers Mirivue. Le système KDE/Polkit conserve la décision d'autorisation. Aucun mode admin continu, aucune lecture de fichier protégé par Mirivue. Bloquer les entrées administratives implicites dans lancement/restauration/navigation/inventaire et transferts génériques (compléter l’audit des chemins natifs de drag/drop et menus avant mode interne).

## Pour une intégration interne réelle

1. Isoler un état d’autorisation éphémère au panneau (ou processus dédié, non-root), distinct des URI ordinaires ; ne jamais restaurer une session privilégiée, enregistrer ses chemins et résultats dans les caches ou les récents, indexer ses médias, déclencher un abonnement ou actualisation automatique. Exiger une transition explicite, détecter worker indisponible et annulation.
2. Présenter un bandeau permanent « Mode administrateur » et un bouton de retour au mode normal, définir précisément quelles opérations KIO sont admises et déclenchées uniquement par une action volontaire, exclure tout appel ordinaire venant d'un autre panneau, historique, D-Bus FileManager1 ou URL externe. Étudier l'ouverture locale, la propriété, les transferts, les menus natifs, les aperçus, les liens, le presse-papiers, les traces et le cache.
3. Qualifier avec Fedora KDE Live 45, VM isolée sans réseau ni données réelles : fixture sous compte synthétique distinct, vrai agent Polkit, refus/annulation, authentification acceptée si le banc le permet ; aucune modification des permissions, pas de root graphique, retour mode normal et indépendance du second panneau. Tester également une session dépourvue du worker. La qualification de la conversion d'URL ou de la disponibilité du helper seule ne valide pas cette intégration. Tant que les contrôles ne sont pas démontrés, ne pas annoncer une parité administrative complète.

### Qualification du refus dans Plasma réel

Le run 53268187589 a montré un défaut de sécurité ergonomique : le panneau refusé et le second panneau sont corrects, mais la boîte statique Qt au travers de l'intégration KDE présente « Yes » comme choix par défaut malgré la demande « No ». Utiliser une boîte Qt Widgets explicitement configurée (toujours avec le thème du bureau), avec Non comme défaut et touche Échap, et vérifier dans la vraie session le refus via Entrée et Échap avant de permettre un clic explicite Oui. Revalider le panneau, l'échec et le chemin après fermeture du dialogue. Ce run n'a pas atteint le prompt Polkit ; ne pas le présenter comme qualifié. [Référence Qt](https://doc.qt.io/qt-6/qmessagebox.html#options-prop).
