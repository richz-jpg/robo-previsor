# Robô previsor

Um robô que prevê sozinho nos torneios de bots do Metaculus (MiniBench e FutureEval). Para cada pergunta aberta, três agentes do Claude Opus 5.6 pesquisam na internet, cada um por si, e dão a sua probabilidade. O robô tira a média e envia com o raciocínio.

Ele roda no GitHub, sem computador ligado. **Só começa a gastar e a enviar depois que você criar a variável `LIGADO` com o valor `sim`.**

## Colocar para funcionar

1. **Conta no Metaculus.** Crie a sua conta em [metaculus.com](https://www.metaculus.com). Em Settings, abra a aba **My Forecasting Bots**, clique em **Create Bot** e copie a chave que aparece. O primeiro robô criado é o que concorre a prêmio, e cada pessoa só tem um.
2. **Inscrição.** Preencha o [formulário de participação](https://forms.gle/aQdYMq9Pisrf1v7d8). O mesmo formulário permite pedir crédito de IA pago pelo Metaculus.
3. **Repositório.** Crie um repositório **público** no GitHub com estes arquivos. No público, o GitHub não cobra os minutos; no privado, os 2.000 minutos grátis por mês não bastam. As senhas não ficam visíveis em nenhum dos dois.
4. **Senhas.** No repositório, em Settings > Secrets and variables > Actions, aba **Secrets**, crie `METACULUS_TOKEN` com a chave do passo 1 e **uma** destas, conforme quem paga o Opus:

   | Segredo | Quem paga | Como conseguir |
   |---|---|---|
   | `CLAUDE_CODE_OAUTH_TOKEN` | o seu plano do Claude (usa o mesmo limite do seu uso normal) | rode `claude setup-token` no seu computador |
   | `ANTHROPIC_API_KEY` | crédito da API, por uso | [platform.claude.com](https://platform.claude.com) |
   | `OPENROUTER_API_KEY` | o crédito que o Metaculus der | vem na resposta do formulário |

5. **Verificar.** Em Actions > Robô > Run workflow, escolha `verificar`. Ele confere a chave do Metaculus, o Opus e a busca na internet. Tem que aparecer três vezes ✓.
6. **Testar.** Rode de novo com `teste`. Ele prevê na área de testes do Metaculus, que não vale ponto.
7. **Ligar.** Na aba **Variables** do mesmo lugar do passo 4, crie `LIGADO` com o valor `sim`. Para desligar, apague ou troque o valor.

Nunca cole uma senha em conversa, código ou arquivo do repositório.

## Relógio

O agendamento do GitHub falha muito: pula rodadas e às vezes fica horas parado. As perguntas ficam abertas por poucas horas, então o robô tem um relógio próprio (`relogio.yml`): cada batida espera 15 minutos, chama uma rodada e chama a próxima batida. Rodada sem pergunta nova não gasta nada do Claude.

Para a espera não ocupar uma máquina do GitHub, em **Settings > Environments > relogio** marque **Wait timer**, escreva `15` e clique em **Save protection rules**. Com `LIGADO` desligado o relógio para. Ao ligar de novo, abra **Actions > Relógio > Run workflow** uma vez.

## Relógio externo

Só se o relógio de cima falhar. É um serviço de fora, grátis, que chama o robô de 20 em 20 minutos.

1. Crie uma [chave do GitHub](https://github.com/settings/personal-access-tokens/new) só para isso. Em **Repository access**, escolha **Only select repositories** e marque só este. Em **Permissions**, dê **Actions: Read and write** e mais nada.
2. Crie uma conta em [cron-job.org](https://cron-job.org) e um **cronjob** com:
   - URL: `https://api.github.com/repos/SEU-USUARIO/robo-previsor/actions/workflows/robo.yml/dispatches`
   - Horário: a cada 20 minutos
   - Método: `POST`
   - Cabeçalhos: `Authorization` com `Bearer SUA-CHAVE` e `Accept` com `application/vnd.github+json`
   - Corpo: `{"ref":"main","inputs":{"modo":"torneio","automatico":"true"}}`

A chave só consegue mexer nas rodadas deste repositório. Se vazar, apague a chave no GitHub. A variável `LIGADO` continua sendo o botão de desligar.

## Acompanhar

- `placar`, em Run workflow, mostra quantas perguntas foram previstas, quantas passaram em branco e os pontos.
- Cada rodada diz o que fez e o custo de tabela. Se você usa o plano do Claude, esse valor não é cobrado: ele mostra o tamanho do uso.
- O registro nunca mostra a previsão nem o texto da pergunta, porque num repositório público qualquer um lê.

## Ajustes (aba Variables, todos opcionais)

| Variável | Padrão | O que muda |
|---|---|---|
| `AGENTES` | 3 | quantos agentes por pergunta; o gasto cresce junto |
| `ESFORCO` | medium | quanto o Opus pensa (low, medium, high) |
| `TETO_USD_POR_RODADA` | 25 | para de começar chamadas novas quando a rodada chega aqui |
| `TETO_USD_POR_AGENTE` | 3 | limite de um agente (só pelo Claude Code) |
| `MAX_PERGUNTAS` | 10 | perguntas por rodada; as outras ficam para a próxima |
| `TORNEIOS` | minibench,fall-futureeval-2026,spring-futureeval-2027 | em quais torneios entrar |
| `CEREBRO` | auto | `claude-code` ou `api`, se houver mais de uma senha |

O nome do torneio de 2027 segue o padrão dos anteriores e precisa ser conferido quando ele abrir. Enquanto não existir, o robô só pula.

## Regras do torneio que você precisa respeitar

- Nada de gente no meio: não olhe uma pergunta aberta para depois mexer no robô, e não rode de novo porque não gostou de uma previsão.
- Melhorias valem só para perguntas futuras.
- Toda previsão vai com o raciocínio no comentário. O robô já faz isso.
- Um robô por pessoa. No fim da temporada tem uma pesquisa obrigatória para receber.

## Por que ele é assim

- **Agente que pesquisa e prevê na mesma conversa.** Nas medições publicadas pelo No-Stream/metaculus-bot (85 perguntas desta temporada), esse formato ganhou de pergunta única com resumo de notícias nos sete modelos comparados.
- **Pesquisas separadas.** As piores perdas vieram de todos os previsores lerem o mesmo resumo errado.
- **Média simples.** Debate entre agentes, "extremizar" e recalibrar não ajudaram.
- **Não perder pergunta.** Se só um agente responder, o robô envia o que tem. Se faltar pouco tempo, prevê sem pesquisar.

## Mexer no código

```
uv sync
uv run pytest
```

Os testes rodam contra um Metaculus de mentira e não gastam nada. Licença MIT; créditos em [AVISOS-DE-TERCEIROS.md](AVISOS-DE-TERCEIROS.md).
