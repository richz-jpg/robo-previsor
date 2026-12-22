"""
O robô: vários agentes Opus independentes por pergunta, média das previsões, envio com comentário.

Cada agente pesquisa e prevê na mesma conversa. No placar do Metaculus do outono de 2026, sete
modelos foram testados dos dois jeitos nas mesmas 85 perguntas, e os sete foram melhor pesquisando
como agente do que recebendo um resumo pronto (levantamento de No-Stream/metaculus-bot).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

import numpy as np
from forecasting_tools import (
    BinaryQuestion,
    DateQuestion,
    ForecastBot,
    MetaculusQuestion,
    MultipleChoiceQuestion,
    NumericDistribution,
    NumericQuestion,
    Percentile,
    PredictedOption,
    PredictedOptionList,
    ReasonedPrediction,
)
from forecasting_tools.data_models.questions import DiscreteQuestion

from robo import contexto, curva, instrucoes, leitura
from robo.cerebro import ErroDeCota, Gasto, TetoDeGasto

logger = logging.getLogger(__name__)

BINARIO_MIN, BINARIO_MAX = 0.02, 0.98
MAX_FAIXAS_NA_TABELA = 60
FOLGA_ANTES_DE_FECHAR = 150  # segundos guardados para enviar previsão e comentário


class PerguntaFechando(RuntimeError):
    pass


class CurvaPronta(NumericDistribution):
    """Distribuição com a curva já nas regras do Metaculus: vai para o site sem ser refeita."""

    pontos: list[float]

    def get_cdf(self) -> list[Percentile]:
        n = len(self.pontos) - 1
        return [
            Percentile(value=curva.nominal(i / n, self.lower_bound, self.upper_bound, self.zero_point), percentile=p)
            for i, p in enumerate(self.pontos)
        ]


def limites(q: NumericQuestion | DateQuestion) -> tuple[float, float]:
    if isinstance(q, DateQuestion):
        return q.lower_bound.timestamp(), q.upper_bound.timestamp()
    return q.lower_bound, q.upper_bound


def faz_curva_pronta(pontos: np.ndarray, q: NumericQuestion | DateQuestion) -> CurvaPronta:
    curva.confere(pontos, q.open_lower_bound, q.open_upper_bound)
    baixo, alto = limites(q)
    n = len(pontos) - 1
    return CurvaPronta(
        pontos=[float(p) for p in pontos],
        declared_percentiles=[
            Percentile(value=curva.nominal(i / n, baixo, alto, q.zero_point), percentile=float(p))
            for i, p in enumerate(pontos)
        ],
        open_upper_bound=q.open_upper_bound,
        open_lower_bound=q.open_lower_bound,
        upper_bound=alto,
        lower_bound=baixo,
        zero_point=q.zero_point,
        cdf_size=len(pontos),
        strict_validation=False,
        is_date=isinstance(q, DateQuestion),
    )


def _bonito(x: float) -> str:
    return f"{x:.10g}"


def usa_tabela(q: MetaculusQuestion) -> bool:
    return isinstance(q, DiscreteQuestion) and q.cdf_size - 1 <= MAX_FAIXAS_NA_TABELA and q.zero_point is None


def rotulos_discretos(q: DiscreteQuestion) -> list[str]:
    faixas = q.cdf_size - 1
    passo = (q.upper_bound - q.lower_bound) / faixas
    dentro = [_bonito(round(q.lower_bound + (k + 0.5) * passo, 9)) for k in range(faixas)]
    rotulos = [f"exactly {x}" for x in dentro]
    if q.open_lower_bound:
        rotulos.insert(0, f"lower than {dentro[0]}")
    if q.open_upper_bound:
        rotulos.append(f"higher than {dentro[-1]}")
    return rotulos


def formato(q: MetaculusQuestion) -> str:
    if isinstance(q, BinaryQuestion):
        return instrucoes.formato_binario()
    if isinstance(q, MultipleChoiceQuestion):
        return instrucoes.formato_tabela(q.options, "option")
    if usa_tabela(q):
        return instrucoes.formato_tabela(rotulos_discretos(q), "possible outcome")
    if isinstance(q, DateQuestion):
        return instrucoes.formato_percentis(
            q.lower_bound.date().isoformat(), q.upper_bound.date().isoformat(),
            q.open_lower_bound, q.open_upper_bound, "", data=True,
        )
    if isinstance(q, NumericQuestion):
        baixo = q.nominal_lower_bound if q.nominal_lower_bound is not None else q.lower_bound
        alto = q.nominal_upper_bound if q.nominal_upper_bound is not None else q.upper_bound
        return instrucoes.formato_percentis(
            _bonito(baixo), _bonito(alto), q.open_lower_bound, q.open_upper_bound, q.unit_of_measure or "", data=False
        )
    raise ValueError(f"tipo de pergunta sem suporte: {type(q).__name__}")


def le_previsao(q: MetaculusQuestion, texto: str):
    """Do texto do Opus para a previsão no tipo que a biblioteca do Metaculus espera."""
    if isinstance(q, BinaryQuestion):
        return min(BINARIO_MAX, max(BINARIO_MIN, leitura.ler_probabilidade(texto)))
    if isinstance(q, MultipleChoiceQuestion):
        chances = leitura.ler_tabela(texto, q.options)
        piso = min(0.01, 0.2 / len(q.options))
        chances = {o: max(p, piso) for o, p in chances.items()}
        total = sum(chances.values())
        return PredictedOptionList(
            predicted_options=[PredictedOption(option_name=o, probability=p / total) for o, p in chances.items()]
        )
    if usa_tabela(q):
        valores = list(leitura.ler_tabela(texto, rotulos_discretos(q)).values())
        abaixo = valores.pop(0) if q.open_lower_bound else 0.0
        acima = valores.pop() if q.open_upper_bound else 0.0
        return faz_curva_pronta(
            curva.curva_de_faixas(valores, abaixo, acima, q.open_lower_bound, q.open_upper_bound), q
        )
    pares = leitura.ler_datas(texto) if isinstance(q, DateQuestion) else leitura.ler_percentis(texto)
    baixo, alto = limites(q)
    if isinstance(q, DiscreteQuestion):
        # "10% de chance de ser até 5" vale na borda de cima da faixa do 5.
        meia = (alto - baixo) / (q.cdf_size - 1) / 2
        pares = [(p, v + meia) for p, v in pares]
    pontos = curva.curva_de_percentis(
        pares, baixo, alto, q.zero_point, q.open_lower_bound, q.open_upper_bound, q.cdf_size
    )
    _confere_unidade(pares, baixo, alto)
    return faz_curva_pronta(pontos, q)


def _confere_unidade(pares: list[tuple[float, float]], baixo: float, alto: float) -> None:
    """Quase sempre que tudo cai longe da faixa da pergunta, o erro é de unidade (3 em vez de 3.000.000)."""
    largura = alto - baixo
    if pares[-1][1] < baixo - 0.5 * largura or pares[0][1] > alto + 0.5 * largura:
        raise ValueError(
            "all percentiles fall far outside the question's range, so the unit is probably wrong; check the unit"
        )


class RoboPrevisor(ForecastBot):
    def __init__(self, *, cerebro, gasto: Gasto, max_paralelo: int = 4, com_contexto: bool = True, **resto):
        super().__init__(**resto)
        self.cerebro = cerebro
        self.gasto = gasto
        self.max_paralelo = max_paralelo
        self.com_contexto = com_contexto
        self.parou: str = ""  # motivo que vale para a rodada toda: cota ou teto de gasto
        self._vagas = asyncio.Semaphore(max_paralelo)
        self._contextos: dict[int, asyncio.Task] = {}
        self._sem_busca: set[int] = set()

    @classmethod
    def _llm_config_defaults(cls):
        return {"default": None}

    # ---------------------------------------------------------------- uma pergunta

    async def _run_individual_question(self, question):
        try:
            return await super()._run_individual_question(question)
        except Exception:
            fecha_em = self._segundos_ate_fechar(question)
            # Se a pesquisa falhou e não haverá outra rodada a tempo, um palpite sem busca vale mais que nada.
            if self.parou or fecha_em > 3600 or fecha_em < 2 * FOLGA_ANTES_DE_FECHAR or id(question) in self._sem_busca:
                raise
            logger.warning("%s: última chance, prevendo sem busca", _nome(question))
            self._sem_busca.add(id(question))
            return await super()._run_individual_question(question)

    async def run_research(self, question: MetaculusQuestion) -> str:
        """Uma conversa inteira de um agente: pesquisa, raciocínio e resposta já conferida."""
        pedido = instrucoes.pergunta_completa(question, formato(question), await self._contexto(question))
        com_busca = id(question) not in self._sem_busca
        anterior = ""
        ultimo_erro: Exception | None = None
        for _ in range(3):
            try:
                texto = await self._chama(question, pedido + anterior, com_busca and not anterior)
            except (ErroDeCota, TetoDeGasto, PerguntaFechando):
                raise
            except Exception as e:  # noqa: BLE001 - tempo esgotado ou falha passageira: tenta de novo
                ultimo_erro = e
                logger.warning(
                    "%s: tentativa falhou (%s)", _nome(question), getattr(e, "motivo", "") or type(e).__name__
                )
                continue
            try:
                le_previsao(question, texto)
                return texto
            except ValueError as e:
                ultimo_erro = e
                logger.warning("%s: resposta fora do formato, pedindo de novo", _nome(question))
                anterior = instrucoes.correcao(str(e)) + texto
        raise RuntimeError(f"agente sem resposta depois de 3 tentativas: {ultimo_erro!r}")

    async def _chama(self, question, pedido: str, com_busca: bool) -> str:
        async with self._vagas:
            if self.parou:
                raise ErroDeCota(self.parou)
            sobra = self._segundos_ate_fechar(question) - FOLGA_ANTES_DE_FECHAR
            if sobra < 60:
                raise PerguntaFechando("a pergunta fecha antes de dar tempo de prever")
            try:
                self.gasto.confere()
                resposta = await self.cerebro.pensar(
                    instrucoes.SISTEMA, pedido, com_busca, limite=min(sobra, self.cerebro.limite_segundos)
                )
            except (ErroDeCota, TetoDeGasto) as e:
                self.parou = str(e)
                raise
            except Exception as e:
                self.gasto.soma(_nome(question), None, repr(e), getattr(e, "usd", 0.0))
                raise
            self.gasto.soma(_nome(question), resposta)
            return resposta.texto

    async def _contexto(self, question) -> str:
        if not self.com_contexto:
            return ""
        chave = id(question)
        if chave not in self._contextos:
            self._contextos[chave] = asyncio.create_task(asyncio.to_thread(contexto.monta, question))
        return await self._contextos[chave]

    @staticmethod
    def _segundos_ate_fechar(question) -> float:
        if question.close_time is None:
            return float("inf")
        fecha = question.close_time
        if fecha.tzinfo is None:
            fecha = fecha.replace(tzinfo=timezone.utc)
        return (fecha - datetime.now(timezone.utc)).total_seconds()

    # ---------------------------------------------------------------- leitura e média

    async def _previsao(self, question, research: str) -> ReasonedPrediction:
        return ReasonedPrediction(
            prediction_value=le_previsao(question, research), reasoning=leitura.bloco_final(research).strip()
        )

    _run_forecast_on_binary = _previsao
    _run_forecast_on_multiple_choice = _previsao
    _run_forecast_on_numeric = _previsao
    _run_forecast_on_date = _previsao

    async def _aggregate_predictions(self, predictions, question):
        if not predictions:
            raise ValueError("nenhuma previsão para juntar")
        if isinstance(question, BinaryQuestion):
            return float(np.mean(predictions))
        if isinstance(question, MultipleChoiceQuestion):
            return PredictedOptionList(
                predicted_options=[
                    PredictedOption(
                        option_name=o,
                        probability=float(np.mean([
                            next(x.probability for x in p.predicted_options if x.option_name == o) for p in predictions
                        ])),
                    )
                    for o in question.options
                ]
            )
        return faz_curva_pronta(curva.media([np.array(p.pontos) for p in predictions]), question)

    @classmethod
    def _format_main_research(cls, report_number: int, predicted_research) -> str:
        """No comentário, a pesquisa aparece uma vez só; o raciocínio vai na parte de previsões."""
        nota = predicted_research.research_report.rsplit(leitura.MARCA, 1)[0].strip()
        return super()._format_main_research(
            report_number, predicted_research.model_copy(update={"research_report": nota or "(no research note)"})
        )


def _nome(question) -> str:
    """Como a pergunta aparece no registro. Só o número: o registro de um repositório público é público."""
    return f"pergunta {question.id_of_post or question.id_of_question or '?'}"
