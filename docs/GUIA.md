# musiclib – guia de instalação e uso (Windows)

O **musiclib** junta num lugar só as suas músicas: playlists do Spotify, playlists do YouTube e as pastas de mp3 que você já tem no computador. Ele tem um player embutido, baixa o que estiver faltando, acha músicas duplicadas e muito mais. É grátis e não precisa de login no Spotify nem no YouTube.

> Este guia é para quem **só quer usar** o programa. Para a lista completa de recursos, veja o [README](../README.md).

---

## 1. O que você precisa

| Programa | Para quê | Obrigatório? |
|---|---|---|
| **Python 3.10 ou mais novo** | roda o musiclib | sim |
| **ffmpeg** | converter o que for baixado em mp3 | só para *baixar* músicas |

Tudo é gratuito. Não precisa instalar nada na mão: o `Instalar.bat` (passo 2) cuida do Python, do ffmpeg e do resto.

---

## 2. Instalar

### 2.1 Baixar o musiclib

**Opção A – sem Git (mais simples):**
1. Abra <https://github.com/xBetex/music-library>
2. Clique no botão verde **Code → Download ZIP**.
3. Extraia o ZIP numa pasta que você vá lembrar, por exemplo `C:\musiclib` (não rode de dentro do ZIP).

**Opção B – com Git:**

```powershell
git clone https://github.com/xBetex/music-library.git C:\musiclib
```

### 2.2 Rodar o instalador

Dentro da pasta, dê **duplo clique em `Instalar.bat`**. Ele faz tudo sozinho, uma vez só:

1. procura o **Python** (se não achar, instala com o `winget`; nesse caso feche a janela e dê duplo clique em `Instalar.bat` de novo);
2. instala as **dependências** do programa (precisa de internet; pode levar alguns minutos);
3. instala o **ffmpeg** se não encontrar (usado só para baixar músicas);
4. pergunta se você quer um **atalho "musiclib" na Área de Trabalho** (responda Enter para sim).

No final aparece "Pronto!". Se aparecer algum erro em vermelho, confira a internet e rode `Instalar.bat` outra vez.

> **Se o Windows avisar "O Windows protegeu o computador"**, clique em *Mais informações → Executar assim mesmo*. É só um script de texto; você pode abrir o `Instalar.bat` no Bloco de Notas para ver o que ele faz.

### 2.3 Instalação manual (só se o instalador não funcionar)

No **PowerShell**:

```powershell
winget install Python.Python.3.12
winget install Gyan.FFmpeg
```

Feche e abra o PowerShell de novo, confira com `python --version` e `ffmpeg -version`, e então:

```powershell
cd C:\musiclib
pip install -e ".[art,presence]"
```

Se o `python` abrir a Microsoft Store ou disser que não foi encontrado, instale pelo site <https://www.python.org/downloads/> e **marque a caixinha "Add python.exe to PATH"** na primeira tela do instalador.

---

## 3. Abrir o programa

Dê **duplo clique em `MusicLibrary.bat`** (ou no atalho da Área de Trabalho), dentro da pasta `C:\musiclib`. A janela do musiclib abre.

Sem o atalho: clique com o botão direito no `MusicLibrary.bat` → *Enviar para → Área de trabalho (criar atalho)*.

**Fixar na barra de tarefas:** com o programa aberto, clique com o botão direito no ícone dele na barra de tarefas → **Fixar na barra de tarefas**. Daí em diante é só clicar nesse ícone. Se o musiclib já estiver aberto (mesmo escondido na bandeja), o clique traz a janela de volta em vez de abrir outra cópia. Se você mudar a pasta do programa de lugar ou atualizar o Python, desafixe e fixe de novo.

Se nada abrir, rode no PowerShell para ver o erro:

```powershell
cd C:\musiclib
python -m musiclib.gui
```

Os seus dados ficam no arquivo **`library.db`**, dentro da pasta do programa. Ele é criado sozinho na primeira vez. **Faça cópia desse arquivo de vez em quando**: é a sua biblioteca inteira.

---

## 4. Primeiros passos

Os nomes dos menus estão em inglês, como no programa. Pelo teclado: **Alt + a letra do menu** abre o menu (`F` File, `P` Playlists, `L` Library, `O` Online, `D` Download, `Y` Player, `V` View, `H` Help); as letras aparecem sublinhadas enquanto o Alt está pressionado. Com um menu aberto, as setas andam pelos itens (→ abre um submenu ou passa para o próximo menu, ← volta), **Enter** escolhe, **Esc** fecha e uma letra pula para o item que começa com ela. Com o mouse, apontar para outro nome da barra troca de menu e clicar fora fecha.

### 4.1 Trazer suas playlists

- **File → Import Spotify URL…** e cole o link de uma playlist *pública* do Spotify (`https://open.spotify.com/playlist/...`).
- **File → Import YouTube URL…** para playlists do YouTube.

Cada importação roda em segundo plano; a barra de progresso aparece embaixo. As playlists entram na lista e as músicas aparecem na tabela.

> Para uma playlist ser importada ela precisa ser **pública**. No Spotify: playlist → `…` → *Tornar pública*.

- **File → Import Spotify profile URL…**: cole o link de um *perfil* (`open.spotify.com/user/...`) para importar de uma vez as playlists públicas dele (o Spotify mostra só cerca de 10 por perfil sem login).

### 4.2 Ligar as músicas que você já tem

**File → Scan folder…** e escolha a pasta onde estão seus mp3. O programa descobre qual arquivo é de qual música (pelas tags ou pelo nome `Artista - Título.mp3`). Na tabela, a coluna de arquivo local passa a mostrar o que você já tem.

### 4.3 Baixar o que falta

1. Escolha uma playlist na lista da esquerda e o filtro **Missing** (faltando).
2. Menu **Download → Download missing…**: abre uma lista com as músicas que faltam. **Escolha quais baixar** (clique, Ctrl/Shift para várias, ou *Select all* / *Select none*) e clique em *Download*. As que você já tinha destacado na tabela vêm marcadas.
3. Escolha a pasta de destino e confirme.
4. As músicas baixam como mp3 com capa e tags. Quem falhar fica anotado: use **Download → Retry failed downloads…** depois. Ele mostra a lista das que falharam, com a playlist de cada uma e o motivo (YouTube recusou, restrição de idade, nenhum vídeo bateu…); as da playlist aberta já vêm marcadas, e você escolhe quais tentar de novo.

Se você apagar (ou mover) músicas baixadas pelo Explorer, o programa percebe sozinho, ao abrir ou quando você volta para a janela dele: elas passam a aparecer como faltando (*Missing*) e o **Download missing** baixa de novo. Músicas num HD externo desconectado não são esquecidas.

Para apagar músicas do computador pelo próprio programa: botão direito nelas → **Delete file from computer…** (ou **Library → Delete selected songs' files…**). O arquivo vai para a **Lixeira**, de onde dá para restaurar, e a música continua na biblioteca e nas playlists, como faltando, então o **Download missing** baixa de novo. Se ela estiver tocando, para antes. Ao apagar uma playlist, marque **Also delete the files…** para mandar para a Lixeira também os arquivos das músicas que não estão em nenhuma outra playlist.

Baixe apenas o que você tem direito de baixar.

### Baixar várias playlists de uma vez

1. Abra a página **Playlists** (**Ctrl + 2**) ou a aba **Playlists** à direita e selecione várias playlists com **Ctrl** ou **Shift** + clique. O campo de filtro ajuda a achar playlists.
2. Clique com o botão direito numa delas → **Download N playlists (one folder each)…**.
3. A lista mostra tudo o que falta, com a pasta de cada música. Desmarque o que não quiser e clique em **Download**.
4. Escolha a pasta de destino. **Cada playlist vai para a sua própria pasta**, com um arquivo `.m3u` dentro. Uma música que está em duas playlists é baixada uma vez só, na primeira.
5. Se forem **mais de 500 músicas**, o programa avisa o total e o espaço aproximado em disco, e a resposta padrão é *Não*. Dá para **cancelar** pela barra de status; o que já foi baixado fica.

### 4.4 Ouvir

- A lista mostra **todas** as músicas, por maior que seja a biblioteca (ela desenha só as linhas que aparecem na tela, então 40 mil músicas rolam, ordenam e buscam tão rápido quanto 40). Na lista: **↑ / ↓**, **Page Up / Page Down**, **Home / End** andam (com **Shift**, selecionam do ponto onde você estava); **Ctrl + A** seleciona todas; **Ctrl + clique** marca ou desmarca uma, **Shift + clique** marca um trecho.
- A **busca** (campo *Search*) ignora acentos, maiúsculas e a ordem das palavras: *legiao tempo* acha *Legião Urbana - Tempo Perdido*. Ela procura no artista, no título, nas playlists e nos donos, e roda quando você para de digitar (ou ao apertar **Enter**).
- **Duplo clique** numa música toca ela. Músicas sem arquivo local abrem o link no Spotify/YouTube.
- **Espaço** pausa/toca. **Ctrl + →** próxima, **Ctrl + ←** anterior.
- Menu **Player → Audio output** troca a saída de áudio (caixas, fone).
- **Fechar a janela (X) não fecha o programa**: ele vai para a **bandeja do sistema** (perto do relógio) e a música continua. Clique no ícone da bandeja para abrir de novo; botão direito nele: tocar/pausar, próxima, anterior, aleatória e **Quit** (sair de verdade). Para o X fechar mesmo, desmarque **View → Close button hides the window to the tray**.
- Botão direito numa música: *Play next*, *Add to queue*, *Add to playlist*…
- A aba **History** (à direita) é o seu **histórico**: tudo o que você ouviu, da mais recente para a mais antiga. Duplo clique toca de novo; botão direito: *Play next*, *Add to queue* ou *Show in the song list*. *Clear history…* apaga o histórico (a contagem de reproduções de cada música continua). No terminal: `python -m musiclib history` (e `--days 30 --top` para as mais ouvidas do mês).

### 4.5 Fila e playlists suas

- A **página Playlists** mostra todas as playlists numa tabela grande: clique em **Playlists** no seletor *Songs | Playlists* (canto de cima, à esquerda) ou aperte **Ctrl + 2** (**Ctrl + 1** volta para as músicas). Cada linha mostra quantas músicas a playlist tem, quantas ainda não têm arquivo (*Missing*), a duração, quantas vezes as músicas dela foram ouvidas e quando foi a última, de onde ela veio e de quem é. Clique no título de uma coluna para ordenar; *Show* mostra só as suas, só as importadas ou só as inteligentes, e o campo *Filter* procura pelo nome ou dono. **Duplo clique** (ou **Enter**) abre a playlist na lista de músicas; **botão direito**: tocar, pôr na fila, baixar o que falta, exportar, postar no Discord, renomear (**F2**, só as suas), apagar (**Del**, também as importadas) ou atualizar do Spotify/YouTube. Selecione várias (Ctrl/Shift) para baixar todas de uma vez. O programa abre na página que você usou por último.

- A aba **Queue** (à direita) é a fila: arraste músicas de qualquer playlist para ela.
- **O programa continua de onde você parou:** ao abrir de novo, a janela volta do mesmo tamanho e no mesmo lugar, com a mesma playlist, *Shuffle* e *Repeat*, e a fila como estava; a música que tocava fica parada no ponto onde estava: aperte ▶ para continuar. Isso é salvo a cada meio minuto, então uma queda de luz perde pouco.
- **Playlists → New playlist…** (ou o botão **New…** na aba *Playlists*) cria uma playlist sua. A lista de músicas **continua como estava**, e a aba *Playlists* abre com a nova playlist marcada. Para colocar músicas nela, de qualquer um destes jeitos:
  1. selecione músicas na lista principal (Ctrl/Shift para várias) e clique em **Add selected songs**;
  2. arraste as músicas até o nome da playlist (as brancas são suas; as cinzas são importadas e não aceitam);
  3. botão direito nas músicas → *Add to playlist*.
- Na aba *Playlists*, botão direito numa playlist → **Open playlist** (abre) ou **Download playlist…** (baixa o que falta nela). Botão direito numa música → **Download song** (baixa só aquela). Há um filtro para achar playlists pelo nome ou dono.
- Em playlists suas dá para mudar a ordem arrastando (ou **Alt + ↑ / Alt + ↓**). Playlists importadas do Spotify/YouTube não dá para editar, mas dá para apagar (botão direito → *Delete…*); as músicas ficam na biblioteca, e importar de novo traz a playlist de volta.

### 4.6 Atalhos que funcionam com outro programa em foco

| Teclas | Ação |
|---|---|
| `Ctrl + Alt + ↑` | tocar / pausar |
| `Ctrl + Alt + →` | próxima |
| `Ctrl + Alt + ←` | anterior |
| `Ctrl + Alt + ↓` | música aleatória |

Dá para desligar em **Player → Global hotkeys**.

---

## 5. Outras coisas úteis

- **Library → Find duplicates (by name)**: mostra músicas repetidas e pergunta antes de juntar.
- **Library → Relink loose files…**: junta arquivos soltos que são, na verdade, músicas que já estão na biblioteca.
- **Online → Update playlist from Spotify/YouTube…**: atualiza uma playlist importada com as novidades.
- **View → Stats dashboard (opens in browser)**: abre uma página com gráficos da sua biblioteca.
- **File → Export .m3u…**: exporta a playlist para outros players.
- **View → Switch dark / light theme**: tema claro/escuro (a barra de menus, os menus e os de botão direito acompanham o tema; a barra de título também, no Windows 11).

### Mostrar o que está tocando no Discord (opcional)

Em **View → Show what I'm playing on Discord**. Na primeira vez ele pede um *Application ID*: crie um aplicativo grátis em <https://discord.com/developers/applications> (o nome que você der aparece como "Ouvindo ..."), copie o **Application ID** e cole. O Discord (programa de computador) precisa estar aberto. Detalhes no [README](../README.md#discord-now-playing-rich-presence).

---

## 6. Problemas comuns

| Problema | O que fazer |
|---|---|
| `python` não é reconhecido | Feche e reabra o PowerShell. Se continuar, reinstale o Python marcando **Add python.exe to PATH**. |
| O download falha dizendo que o `ffmpeg` não existe | Rode `winget install Gyan.FFmpeg`, feche e reabra o programa. |
| O YouTube pede "confirm you're not a bot" | Use o terminal: `python -m musiclib download <pasta> --cookies-from-browser firefox` (precisa estar logado no YouTube no Firefox). |
| A importação do Spotify falha | O Spotify às vezes muda a página. Confira se a playlist é pública e tente de novo mais tarde; atualize o programa (seção 7). |
| A playlist importa incompleta (ex.: 30 de 33 músicas) | O Spotify só entrega as primeiras ~30 músicas na página; o resto é lido por um Edge invisível, via pacote `playwright`. Rode `pip install playwright` (ou `pip install -e .` de novo na pasta do programa), confirme que o **Microsoft Edge** está instalado e importe a playlist outra vez. |
| Não abre ao clicar duas vezes no `.bat` | Rode `python -m musiclib.gui` no PowerShell dentro da pasta e leia a mensagem de erro. |
| Quero um perfil inteiro do Spotify | **File → Import Spotify profile URL…** (ou `python -m musiclib import-spotify-profile <link>`). O Spotify mostra só cerca de 10 playlists por perfil sem login. |

---

## 7. Atualizar o programa

- Se baixou o ZIP: baixe o ZIP novo e extraia **por cima** da pasta, mantendo o seu `library.db`.
- Se usou o Git:

```powershell
cd C:\musiclib
git pull
pip install -e ".[art,presence]"
```

A sua biblioteca é atualizada automaticamente na primeira vez que abrir. Mesmo assim, guarde uma cópia do `library.db` antes.

---

## 8. Usar pelo terminal (opcional)

Tudo que o programa faz também existe em comandos. Alguns exemplos (dentro da pasta `C:\musiclib`):

```powershell
python -m musiclib import-spotify https://open.spotify.com/playlist/<id>
python -m musiclib scan "D:\Musicas"
python -m musiclib missing --playlist "Minha playlist"
python -m musiclib download "D:\Musicas\novas" --playlist "Minha playlist" --limit 20
python -m musiclib random --local --open
python -m musiclib --help
```

Playlists suas também podem ser montadas pelo terminal. As músicas são escritas `"Artista - Título"`, como o programa mostra (acentos e maiúsculas não importam):

```powershell
python -m musiclib playlist-new "Viagem"
python -m musiclib playlist-add "Viagem" "Cazuza - Exagerado" "Lulu Santos - Como uma Onda"
python -m musiclib playlist-remove "Viagem" "Cazuza - Exagerado"
python -m musiclib playlist-rename "Viagem" "Viagem 2026"
```

---

## 9. Privacidade e aviso legal

- O programa funciona **no seu computador**; nada é enviado para o autor. Ele só acessa o Spotify, o YouTube e (para a capa no Discord) o Spotify/iTunes quando você pede.
- O `library.db` guarda tudo (inclusive o endereço do webhook do Discord, se você usar). Não compartilhe esse arquivo.
- Use o musiclib para organizar música que você tem direito de usar e respeite os termos de serviço do YouTube e do Spotify.
