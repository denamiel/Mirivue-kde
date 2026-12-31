# Candidat final Mirivue KDE 1.3.0 — réconciliation du 31 décembre 2026

**Non publié.** Qualification isolée : aucune modification des branches main, testing ou publication, ni des dépôts publics.

## Sources exactes

- RC3 utilisée quotidiennement : `92c325002364e176c2fe59e549d3a7acdd47648e`.
- Stable 1.2.1 : `baa6f49d6adee42ed7c041e1a7c6f628f4212625`.
- Ancêtre commun : `30d7c281af45fc3ee82796f77bf6cffe81740fb7`.

La fusion Git à trois voies a trouvé 17 conflits textuels. Les quatre sources
app.py, panes.py, platform_services.py et native/kio-places-widget.cpp ont
fusionné automatiquement, sans différence par rapport à RC3. Les 32 fichiers
modifiés à l'identique sur les deux branches (dont les garde-fous KIO, la
récupération et leurs tests) sont restés identiques. Les conflits restants
concernent l'identité, les historiques de versions, le conditionnement, les
tests d'identité et la documentation ; les résolutions conservent les fonctions
de RC3, les historiques de 1.2.1 et ses explications de sécurité. Le workflow
historique de publication Kubuntu 1.2.1 est conservé sans déclenchement.

Aucune modification fonctionnelle en dehors de l'identité applicative :
l'identité finale est 1.3.0, RPM 1.3.0-1, DEB 1.3.0-1, AppStream et Python
cohérents. La présence d'une identité finale n'est pas une autorisation de
publication : les gardes actuelles exigent le circuit main protégé et les
contrôles réussis ; la PR est exclusivement une qualification.

## Contrôles à terminer

- Rejouer la qualification Fedora graphique complète, Wayland et KIO natif,
  y compris la corbeille et les interruptions ; comparer les résultats à RC3.
- Vérifier les scénarios indépendants de conflits ignorés, extraction partielle,
  remplacement destructif, mutation concurrente et annulation.
- Construire et installer les paquets Arch et Kubuntu, vérifier la progression
  depuis 1.2.1 ainsi que RC3 lorsque le paquet existe ; conserver les réglages.
- Rejouer la mesure comparative KIO et documenter les limites des tests.
- Vérifier l'absence de publication depuis la PR. Soumettre le résultat à une
  décision explicite avant fusion et publication.

Contrôles préliminaires : tests d'identité et de gardes de publication réussis
dans le cloud ; le cas d'archive RPM cpio attend la CI Fedora. Aucun résultat
de qualification natif définitif n'est revendiqué à ce stade.

Premier passage du candidat 2184d98 : intégrité KIO, mesures et paquet Debian/Ubuntu réussis ; Fedora a refusé la métadonnée AppStream (comparateur traitant 1.3.0-rc.3 comme supérieur à 1.3.0) et signalé l'ordre chronologique des entrées RPM. Correction : les métadonnées publiques de la stable ne contiennent que l'historique des versions stables ; les trois RC restent intégralement documentées dans CHANGELOG.md et leur branche de qualification. Les historiques RPM/DEB suivent la succession stable ; contrôle de l'ordre des dates et des versions ajouté. Aucun garde-fou ni source fonctionnelle modifié. Requalification complète nécessaire.
