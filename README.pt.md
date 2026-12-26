# Portal Gremlin

[English](README.md)

Um gremlin que vive no teu portal e te chateia por causa da tua build de Path of Exile 2. Dás-lhe um guia; ele acompanha o teu progresso e diz-te o próximo passo: que passiva escolher, que gem subir, o que deixaste para trás e se vale a pena guardar o item que acabaste de apanhar.

Feito para quem está a começar. Quem joga és tu; ele só toma conta.

![A página de início, em inglês](docs/home.jpg)

**Versão de teste (0.9.0).** Até agora só o autor a usou, na campanha, com uma personagem. Conta com arestas por limar e [diz-nos quais](../../issues).

## O que faz

**Sozinho, enquanto jogas**

- Segue o teu nível, zona, árvore e mortes pelo registo do jogo.
- Mostra a próxima passiva num desenho da árvore verdadeira, diz o que dá e marca as que já escolheste.
- Diz-te, por cima do jogo, que bónus permanente e que boss há na zona onde entraste (as dicas de bosses cobrem os Atos 1 a 4).
- Avisa-te uma vez quando avanças e deixas um bónus permanente para trás.
- Marca as missões que dão pontos de passivas, quando o registo não deixa dúvidas sobre qual foi.
- Diz-te quando chegas ao nível de uma skill nova, e volta a avaliar os itens guardados sempre que sobes de nível.
- Ao chegares à cidade, junta numa lista tudo o que há a tratar: vestir, melhorar, comprar, destruir e vender.
- Apanha o ficheiro `.build` que descarregaste, sem teres de o mover.
- Procura dados novos do jogo uma vez por dia, para as skills e a árvore acompanharem as atualizações.

**À tua medida**

- Diz quanto já jogaste (Novo no jogo, Já joguei ou Experiente) e ela ajusta as explicações, os avisos e o que mostra. Os conselhos são iguais para todos, e cada coisa muda-se à parte em Opções.
- Quem está a começar tem as palavras do jogo explicadas e um guia sugerido para a sua classe.

**Com um clique teu**

- Mouse 5 em cima de um item: equipar, usar por agora, guardar, ver o preço, vender, desmantelar ou disenchant, e porquê, lado a lado com o que tens vestido. Nos únicos, quanto pedem os outros jogadores. Em orbs, runas e gems: para que servem.
- As orbs, runas e gems contam-se sozinhas, no mesmo clique.
- Na loja de um vendedor, o mesmo clique diz se compras ou não. Esses itens vão para o separador Loja, sem se misturarem com o loot, e a lista limpa-se quando sais da cidade.
- Procurar itens parecidos no site oficial de trade: a aplicação escreve a pesquisa e abre a página no teu browser.
- Waystones: aponta os mods que tornam o mapa perigoso.
- Mouse 4: muda entre avaliar o que apanhas, ver se compras e registar o que vestes.
- F7: esconde e mostra o lembrete, um cartão pequeno por cima do jogo com o que fazer na zona, os bónus e como lutar com o boss. Na cidade diz o que tratar. Em Opções escolhes o sítio ou desligá-lo.
- **Desfazer**, no topo da janela, anula a última alteração (um passo).

O Mouse 4 e o Mouse 5 são os dois botões laterais do rato. Em Opções escolhes outros botões, a língua e o resto, e **Usar os botões do rato dentro do jogo** desliga os cliques de todo.

### A primeira vez

- Uma instalação nova começa em **Registar o que visto**: copia cada peça que tens vestida. A aplicação volta a avaliar o loot quando sais da cidade, ou com o Mouse 4.
- O atalho de copiar do jogo tem de ser o de origem, Ctrl+Alt+C.
- Depois de carregares no link de um guia, tens 30 minutos para descarregar a build antes de a aplicação deixar de esperar por ela.
- Os ficheiros do Path of Building só são lidos para a personagem que estás a jogar, depois de a aplicação a ver subir de nível.

### Materiais

Cada clique soma, por isso copiar o mesmo monte duas vezes conta-o duas vezes. No separador Materiais: **Só o último** e **Tirar um clique** corrigem a conta, **Usei um** tira um depois de o gastares e **Limpar materiais** começa de novo.

**À mão, por agora**

- Marcar uma vez as skills e supports que tens. O [Path of Building](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2) pode preencher isto: importa lá a personagem e grava.
- Marcar os bónus que não dão pontos de passivas: o jogo não os regista.

## Instalar

Precisas do Windows, do [Python 3.12 ou mais recente](https://www.python.org/downloads/) e do jogo **em inglês**. Não há mais nada para instalar.

1. Nesta página, carrega em **Code**, depois em **Download ZIP**. Botão direito no ZIP, **Propriedades**, marca **Desbloquear** se aparecer (só se confias no sítio de onde o tiraste), e depois **Extrair tudo** para uma pasta que fiques, como `C:\Games`.
2. Abre `Portal Gremlin.cmd`. Para o teres no Ambiente de Trabalho, com o ícone dele, abre uma vez `Create shortcut.cmd`.
   O Windows pode avisar-te, porque o ficheiro veio da internet. Se confias nele, escolhe **Mais informações** e **Executar mesmo assim**. O código está todo aqui para o leres antes.
3. Na página de início, escolhe um guia sugerido ou cola o link do teu e segue as indicações.

Mantém o jogo em **Windowed Fullscreen**, senão os avisos não aparecem por cima dele.

Confirma que os botões do rato que deres à aplicação não fazem já nada no jogo, senão um clique faz duas coisas. Não os ponhas em repetição automática no programa do rato.

**Atualizar.** A aplicação avisa-te na página de início quando há uma versão nova.

1. Fecha a aplicação (Opções, **Fechar tudo**).
2. Extrai o ZIP novo e abre o `Create shortcut.cmd` da pasta nova, para o ícone do Ambiente de Trabalho passar a apontar para ela.
3. Se guardas os dados numa pasta `personal` ao lado de `app`, passa essa pasta para a nova. Os dados em `%LOCALAPPDATA%\Portal Gremlin` não precisam de nada.
4. Apaga a pasta antiga.

**Desinstalar.** Fecha a aplicação e apaga a pasta dela, o atalho do Ambiente de Trabalho e `%LOCALAPPDATA%\Portal Gremlin` (cola isso na barra do Explorador). As builds que importaste ficam em `Documentos\My Games\Path of Exile 2\BuildPlanner`.

### Se alguma coisa não funcionar

| O que vês | O que fazer |
|---|---|
| O nível ou a zona não mudam | Abre o jogo e deixa-o à frente uns segundos. O registo é o `logs\Client.txt` dentro da pasta do jogo. |
| "Nada copiado" | Põe o rato em cima de um item e confirma que o atalho de copiar do jogo é Ctrl+Alt+C. |
| "Larga Ctrl, Alt e Shift" | Larga essas teclas e carrega outra vez. |
| "Os botões do rato estão noutra janela do Portal Gremlin" | Fecha a outra e abre esta outra vez. |
| "A porta 8717 está ocupada por outro programa" | Outro programa tem a porta da aplicação: fecha-o ou reinicia o computador. |
| "Não consegui gravar" | Fecha o programa que tem o ficheiro aberto, ou liberta espaço no disco. |

### Ao lado de outras ferramentas

A aplicação não dá preço a itens amarelos: para isso há verificadores de preço. Com um aberto, um Ctrl+C que carregues também é lido aqui. Um filtro de loot como o do [NeverSink](https://www.filterblade.xyz/?game=Poe2) deixa menos para apanhar.

### De onde vêm as builds

A aplicação lê o formato do Build Planner do próprio jogo (`.build`), por isso serve qualquer guia que o exporte. Cola um link do Maxroll, Mobalytics, poe.ninja, pobb.in, poe2db ou do site oficial: a aplicação abre a página, diz-te em que botão carregar e apanha o ficheiro nas tuas Transferências. Também podes escolher ou largar um ficheiro `.build`.

Não descarrega a build por ti, porque alguns destes sites não deixam que um programa o faça.

## É seguro?

**Para a tua conta.** Ninguém pode prometer que uma ferramenta externa nunca dá ban, e a GGG não aprova ferramentas. Isto é o que a aplicação faz, para comparares com as [regras da GGG](https://www.pathofexile.com/developer/docs#policy):

- Envia o atalho de copiar do próprio jogo **uma vez por cada clique teu**. Nunca envia mais nada para o jogo, e só uma cópia da aplicação o pode fazer de cada vez.
- Não envia nada enquanto tens Ctrl, Alt ou Shift carregados.
- Lê o registo do jogo (`Client.txt`, que também tem o chat; o que usa é o nível, a zona, as passivas, as mortes, o nome e a classe da personagem, quando entras no jogo e se estás num mapa), os teus ficheiros `.build` e os que gravas no Path of Building.
- Lê a área de transferência uma vez, logo depois de um item ser copiado com o jogo à frente. O que não for um item é ignorado e não é guardado.
- Para isso vê que programa está à frente e se as poucas teclas que usa (os botões que escolheste, Ctrl, Alt, Shift e C) estão carregadas.
- Grava as builds que importas na pasta `BuildPlanner` do próprio jogo, que a GGG criou para ferramentas.
- Um link do trade só abre a pesquisa no teu browser quando carregas nele; a aplicação não lê o resultado.
- **Não** lê a memória nem o ecrã do jogo, não altera o programa nem os ficheiros de dados dele, não clica por ti e não usa temporizadores para carregar em teclas.

**Para o teu computador.**

- Não tem conta, login nem rastreio. Os teus dados ficam em `%LOCALAPPDATA%\Portal Gremlin`; apaga essa pasta para recomeçar. Se criares uma pasta chamada `personal` ao lado de `app`, ficam lá.
- Guarda uma cópia por dia do equipamento, stash, materiais, skills e opções durante 7 dias, em `backups` dentro dessa pasta. Protegem de enganos, não de um disco avariado.
- Sozinha, só se liga a três sítios e nunca envia os teus itens nem a tua personagem. Como em qualquer pedido na internet, cada site vê o teu endereço IP e a versão da aplicação. Podes desligar cada um em Opções:
  - GitHub, uma vez por dia, para os dados públicos do Path of Building (lidos como texto, nunca executados) e para saber se há uma versão nova desta aplicação.
  - [poe2scout.com](https://poe2scout.com), de 4 em 4 horas, para a lista de preços da tua liga. Pede a lista toda, não os teus itens. Preços com mais de 2 dias não são usados.
  - O site do [RePoE](https://github.com/repoe-fork/repoe), para a imagem de cada item ou skill, uma vez por imagem. Esse site fica a saber que imagens foram pedidas.
- A janela só fala com a aplicação dentro do teu computador. Os outros sites não lhe chegam, nem outro utilizador do Windows no mesmo PC.
- Os ficheiros `.build` e o chat do jogo são tratados como hostis: nenhum consegue correr código na janela nem fingir o teu progresso.
- Sem pacotes de terceiros: só o próprio Python.

## É leve?

A aplicação vê o registo uma vez por segundo e só faz o resto quando algo muda. No computador de teste, a parte em Python gastou menos de 1% de um núcleo e cerca de 50 MB de memória. A janela corre no Microsoft Edge, ou no teu browser se não o tiveres, e gasta mais memória do que isso. Com o jogo aberto podes fechá-la: os avisos continuam, e a aplicação fecha com o jogo.

## O que vem a seguir

| Ideia | Estado |
|---|---|
| Equipamento, skills e atributos diretamente da tua conta | À espera: a GGG não aceita aplicações novas na API |
| Mochila e stash sem clicar | Ainda não há fonte oficial para o PoE2 |
| Dicas de bosses para os Atos 5 e 6 | À espera de guias de confiança |
| Conselhos de combate para cada build | Qualquer pessoa pode escrever: ver [CONTRIBUTING.md](CONTRIBUTING.md) |
| Comparar armas de feitiços e duas armas | Planeado |
| Clicar por ti, ler a memória ou o ecrã | Nunca: é contra as regras da GGG |

## Limites conhecidos

- Só funciona com o jogo em inglês. A aplicação existe em inglês e português: abre em português num Windows em português, e em inglês em todos os outros.
- Não compara armas de feitiços (wands, staves, sceptres) e, com duas armas, só conta uma.
- Cada personagem tem o seu equipamento, loot, stash, skills e build; as orbs, runas e gems são comuns a todas.
- O jogo não regista com que personagem entraste, por isso a aplicação só dá pela troca quando ela sobe de nível. Podes mudá-la à mão no topo da janela; ao reabrir, volta a contar a última que subiu de nível.
- Ainda nenhuma build tem conselhos de combate escritos à mão: o que a aplicação diz sai do teu ficheiro `.build`.
- As dicas de bosses vêm de guias de 2025 e podem ter mudado na 1.0.

## Ajudar

Conta um erro ou pede uma função em [Issues](../../issues). Para traduzir, escrever conselhos para uma build ou mudar o código, vê [CONTRIBUTING.md](CONTRIBUTING.md).

## Licença

[MIT](LICENSE), para o código e os textos deste projeto. Não cobre dados de terceiros nem material da Grinding Gear Games: ver [THIRD_PARTY.md](THIRD_PARTY.md). Os dados de gems, passivas e itens vêm do Path of Building Community, os preços do [poe2scout](https://poe2scout.com) e os nomes das imagens do [RePoE](https://github.com/repoe-fork/repoe). As dicas da campanha são resumos curtos por palavras nossas, com a fonte no separador Guia da aplicação; um autor pode pedir a remoção abrindo uma Issue. O gremlin, o ícone e as paisagens em `app/art/` foram feitos com inteligência artificial (Google Gemini); nada disso vem do jogo. As imagens dos itens e das skills são da Grinding Gear Games: não estão neste repositório, e a aplicação descarrega-as para o teu computador quando precisa delas.

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.

Esta aplicação, feita para te ajudar no jogo, foi implementada com o [Claude Code](https://claude.com/product/claude-code).
