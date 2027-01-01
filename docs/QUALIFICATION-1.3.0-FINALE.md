# Candidat final Mirivue KDE 1.3.0 — réconciliation du 31 décembre 2026

**Version stable publiée.** Le texte historique ci-dessous décrit la qualification isolée avant publication ; les résultats finaux sont détaillés à la fin de ce rapport.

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

## Contrôles prévus avant publication (historique)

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

## Résultat final — 1er janvier 2027

La tête qualifiée `25963eca1c95c933e848bfb0f567f1c41d34d27b` a réussi les cinq workflows : [Fedora](https://github.com/denamiel/Mirivue-kde/actions/runs/53025312151), [Arch](https://github.com/denamiel/Mirivue-kde/actions/runs/53025312122), [Debian/Ubuntu](https://github.com/denamiel/Mirivue-kde/actions/runs/53025312134), [intégrité KIO](https://github.com/denamiel/Mirivue-kde/actions/runs/53025312121) et [mesures](https://github.com/denamiel/Mirivue-kde/actions/runs/53025312119). Les essais de migration et de retour arrière ont vérifié la conservation des données et réglages avec les paquets antérieurs. La [PR 58](https://github.com/denamiel/Mirivue-kde/pull/58) a été fusionnée avec autorisation explicite ; le commit de source publié est `d1f75d2506db241d1c3c01491521318e7035f267`.

- **Fedora 44/45 x86_64 :** [COPR 11635192](https://copr.fedorainfracloud.org/coprs/pdenams/Mirivue-kde/build/11635192/), RPM 1.3.0-1 ; [téléchargement public et signatures vérifiés](https://github.com/denamiel/Mirivue-kde/actions/runs/53063766678).
- **Arch/CachyOS x86_64 :** [publication du dépôt](https://github.com/denamiel/mirivue-arch/actions/runs/53062864072), paquet 1.3.0-1 et base Pacman téléchargés et signatures vérifiées.
- **Kubuntu 26.04 amd64 :** [qualification et migrations](https://github.com/denamiel/Mirivue-kde/actions/runs/53056410711), puis [publication vérifiée](https://github.com/denamiel/Mirivue-kde/actions/runs/53069645762) du même paquet testé. Le [paquet public et SHA256SUMS](https://github.com/denamiel/Mirivue-kde/releases/tag/kubuntu-26.04-deb-v1.3.0-1) ont été retéléchargés et contrôlés : `mirivue-kde_1.3.0-1_amd64.deb`, SHA-256 `e596d3f6ec4a565d99c4bfe50e91f00ae2c964fccacd4db8cd2dc87cd972c593`.

La distribution est vérifiée sur ces canaux. Les limites des tests et [protections provisoires KIO](audit-kio-integrity.md) demeurent : la publication ne démontre pas la résolution des défauts internes de KIO, ni la prise en charge d'une autre distribution que celles qualifiées.
