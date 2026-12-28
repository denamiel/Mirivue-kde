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
