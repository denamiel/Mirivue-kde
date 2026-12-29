# Collage de données du presse-papiers : protection d'un fichier concurrent

## Constat

Le collage natif de données brutes (texte/image, hors URL de fichier)
utilise `KIO::paste`, puis `pasteMimeDataImpl`. Cette fonction vérifie le
nom choisi, mais passe ensuite systématiquement le flag
`KIO::Overwrite` à `Put`, même si le nom était absent.

Dans Fedora 45 / KIO 6.33, un remplissage du volume pendant un remplacement
explicitement confirmé n'a pas supprimé l'ancienne destination dans
l'essai (le fichier `.part` est resté). En revanche, la création externe
d'un fichier de 8 Mio sous le nom initialement absent pendant le PUT
de 32 Mio a été silencieusement écrasée : nouveau contenu complet,
succès retourné par KIO et aucun dialogue de conflit affiché.
[Preuve native](https://github.com/denamiel/Mirivue-kde/actions/runs/52396039760/job/162072342371).

## Candidat de protection

Le nouvel adaptateur conserve le collage du texte et des images ainsi
que le choix du format. La boîte de nom/format est un dialogue Qt natif ;
en cas de conflit, le dialogue KDE RenameDialog permet de choisir un
autre nom ou d'annuler, jamais d'écraser.

Le contenu est écrit par l'API native `KIO::storedPut`, sans Overwrite,
dans un dossier privé aléatoire sur le volume de destination. Le nom
final est publié par un job KIO dédié à la primitive Linux
`renameat2(RENAME_NOREPLACE)`, exécutée hors du fil de l'interface :
aucun test préalable d'existence ne peut autoriser le remplacement.
La publication est refusée si le noyau ou le système de fichiers
ne prend pas en charge cette opération atomique. Aucun remplacement
non atomique de secours n'est tenté.

Le job de publication n'est enregistré par le gestionnaire natif
`KIO::FileUndoManager` comme Put que sur son succès. Le nom proposé est
réutilisé exactement, sans troncature des espaces. La taille attendue,
le propriétaire, le type du fichier préparé et sa synchronisation sont
vérifiés avant publication. Le fichier nouvellement créé reste privé
(mode 0600). Le dossier de préparation est privé (mode 0700).

Le contrôle d'intégrité ne doit pas être interprété comme une garantie
universelle face à une panne physique du volume. La préparation est
supprimée en fin normale uniquement par ses descripteurs de dossier
privé et les deux noms de fichiers appartenant à cette opération,
sans suppression récursive. En cas d'arrêt brutal, une préparation
privée peut rester ; aucun chemin arbitraire n'est récupéré ou supprimé
automatiquement.

Les glisser-déposer bruts dans le navigateur, qui utiliseraient l'API KIO
non protégée, sont refusés en invitant à utiliser Coller dans le dossier ;
les glisser-déposer et collages d'URL de fichiers suivent toujours leur
moteur KIO natif et la politique de conflit correspondante.

## Validation

Le véritable adaptateur natif, compilé sous Fedora 45, a réussi cinq
essais : texte Unicode, image PNG, conflit préexistant avec conservation
des deux, injection d'un fichier externe exactement avant la publication
puis annulation, et même conflit concurrent suivi d'un renommage.
L'original externe est intact dans les deux cas, aucun historique
artificiel n'est créé après annulation, et l'historique natif est
disponible après réussite. Aucune préparation privée résiduelle en fin
normale.
[Preuve](https://github.com/denamiel/Mirivue-kde/actions/runs/52398680134/job/162081267395).

Cette protection accompagne la mesure conservatoire de transfert.
Elle est incluse dans les candidats stable et testing, soumis à la
qualification native et à une contre-expertise avant diffusion. Aucune bibliothèque système n'est
modifiée.
