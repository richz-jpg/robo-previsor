import pytest

from robo.leitura import MARCA, PERCENTIS, ler_datas, ler_percentis, ler_probabilidade, ler_tabela


def com_marca(resto):
    return f"Research note. Probability: 3%\n{MARCA}\nreasoning\n{resto}"


@pytest.mark.parametrize(
    "linha,valor",
    [("Probability: 12%", 0.12), ("**Probability: 7.5%**", 0.075), ("Probability: **99%**", 0.99),
     ("- Probability: 0.4 %", 0.004)],
)
def test_probabilidade(linha, valor):
    assert ler_probabilidade(com_marca(linha)) == pytest.approx(valor)


def test_vale_a_ultima_e_so_depois_da_marca():
    assert ler_probabilidade(com_marca("Probability: 20%\nProbability: 30%")) == 0.30
    with pytest.raises(ValueError):
        ler_probabilidade(com_marca("I would say 30%"))
    with pytest.raises(ValueError):
        ler_probabilidade("Probability: 30%")


def test_intervalo_ou_acima_de_cem_nao_passa():
    with pytest.raises(ValueError):
        ler_probabilidade(com_marca("Probability: 130%"))
    with pytest.raises(ValueError):
        ler_probabilidade(com_marca("Probability: 20-30%"))


def test_tabela_com_opcoes_dificeis():
    opcoes = ["5", "15", "More than 50%: yes", "Other"]
    t = ler_tabela(com_marca("P1: 10%\n**P2**: 20.5%\nP3: 60%   <- More than 50%: yes\nP4 (Other): 9.5%"), opcoes)
    assert t == pytest.approx({"5": 0.1, "15": 0.205, "More than 50%: yes": 0.6, "Other": 0.095})


@pytest.mark.parametrize("corpo", ["P1: 50%", "P1: 50%\nP2: 10%", "P1: 50%\nP2: 50%\nP3: 0%"])
def test_tabela_incompleta_soma_errada_ou_sobrando(corpo):
    with pytest.raises(ValueError):
        ler_tabela(com_marca(corpo), ["a", "b"])


def linhas(valores):
    return com_marca("\n".join(f"Percentile {p:g}: {v}" for p, v in zip(PERCENTIS, valores)))


def test_percentis_com_virgula_negativo_e_cifrao():
    valores = ["-1,200", "-3.5", "0", "$1", "2", "3", "4", "5", "6", "7", "8", "1,000.5", "**2,000**"]
    lidos = [v for _, v in ler_percentis(linhas(valores))]
    assert lidos[0] == -1200 and lidos[3] == 1 and lidos[-2] == 1000.5 and lidos[-1] == 2000


def test_percentis_ruins():
    with pytest.raises(ValueError, match="lower"):
        ler_percentis(linhas([1, 2, 3, 4, 5, 6, 5, 7, 8, 9, 10, 11, 12]))
    with pytest.raises(ValueError, match="plain number"):
        ler_percentis(linhas(["1 million"] + list(range(2, 14))))
    with pytest.raises(ValueError, match="equal"):
        ler_percentis(linhas([4] * 13))
    with pytest.raises(ValueError, match="missing"):
        ler_percentis(com_marca("Percentile 10: 3"))


def test_datas():
    dias = [f"2027-01-{d:02d}" for d in range(1, 14)]
    lidas = ler_datas(linhas(dias))
    assert lidas[1][1] - lidas[0][1] == 86400
