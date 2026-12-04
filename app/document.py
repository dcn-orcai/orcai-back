"""Formato dos dados de um orçamento (dados.json) e sua validação."""
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer, ValidationError, model_validator

from .errors import AppError

Str = Annotated[str, Field(max_length=300)]
Text = Annotated[str, Field(max_length=10_000)]
_number = PlainSerializer(lambda v: format(v, "f"), return_type=str)
Money = Annotated[Decimal, Field(ge=0, le=Decimal("9999999999"), decimal_places=2), _number]
Quantity = Annotated[Decimal, Field(gt=0, le=Decimal("999999999"), decimal_places=4), _number]
Image = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,60}\.(png|jpg|webp|gif)$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Desconto(Model):
    tipo: Literal["percentual", "valor"]
    valor: Money

    @model_validator(mode="after")
    def check(self):
        if self.tipo == "percentual" and self.valor > 100:
            raise ValueError("o desconto percentual não pode passar de 100")
        return self


class Topico(Model):
    rotulo: Str = ""
    texto: Text


COMPANY = "DCN Engenharia Industrial"


class Emitente(Model):
    nome: Annotated[str, BeforeValidator(lambda _: COMPANY)] = Field(COMPANY, description="Fixo. Qualquer outro valor é ignorado.")
    documento: Str = ""
    telefone: Str = ""
    email: Str = ""
    endereco: Str = ""
    cidade: Str = ""
    responsavel: Str = ""
    cargo: Str = ""
    logo: Image | None = Field(None, description="Nome de uma imagem de list_assets.")
    apresentacao: Text = ""
    diferenciais: list[Topico] = Field([], max_length=20)


class Cliente(Model):
    nome: Str = ""
    documento: Str = ""
    contato: Str = Field("", description="Pessoa de contato (A/C).")
    telefone: Str = ""
    email: Str = ""
    endereco: Str = ""


class Item(Model):
    descricao: Text = Field(min_length=1)
    detalhe: Text = ""
    quantidade: Quantity
    unidade: Annotated[str, Field(max_length=20)] = "un"
    preco_unitario: Money
    desconto: Desconto | None = None

    @model_validator(mode="after")
    def check(self):
        if self.desconto and self.desconto.tipo == "valor" and self.desconto.valor > round(self.quantidade * self.preco_unitario, 2):
            raise ValueError("o desconto é maior que o valor do item")
        return self


class Tabela(Model):
    colunas: list[Str] = Field(min_length=1, max_length=8)
    linhas: list[list[Text]] = Field([], max_length=200)

    @model_validator(mode="after")
    def check(self):
        if any(len(linha) != len(self.colunas) for linha in self.linhas):
            raise ValueError("cada linha deve ter uma célula por coluna")
        return self


class Secao(Model):
    titulo: Str = Field(min_length=1)
    nivel: Literal[1, 2] = 1
    texto: Text = Field("", description="Parágrafos separados por linha em branco.")
    topicos: list[Topico] = Field([], max_length=60)
    tabela: Tabela | None = None
    nota: Text = ""


class Anexo(Model):
    titulo: Str = Field(min_length=1)
    imagem: Image
    legenda: Text = ""


class Orcamento(Model):
    numero: Annotated[str, Field(max_length=60)]
    data: date
    validade_dias: int | None = Field(None, ge=1, le=3650)
    titulo: Str = ""
    subtitulo: Str = ""
    referencia: Str = ""
    mostrar_capa: bool = True
    emitente: Emitente
    cliente: Cliente
    descricao: Text = ""
    dados_projeto: list[Topico] = Field([], max_length=60)
    secoes: list[Secao] = Field([], max_length=60, description="Seções antes do investimento.")
    itens: list[Item] = Field([], max_length=300)
    desconto_geral: Desconto | None = None
    prazo: Text = ""
    condicoes_pagamento: list[Topico] = Field([], max_length=60)
    secoes_finais: list[Secao] = Field([], max_length=60, description="Seções depois das condições de pagamento.")
    observacoes: list[Text] = Field([], max_length=60)
    anexos: list[Anexo] = Field([], max_length=20)
    extras: dict[str, Any] = Field({}, description="Dados livres para designs personalizados.")


def validate(data: dict) -> dict:
    try:
        return Orcamento.model_validate(data).model_dump(mode="json")
    except ValidationError as e:
        lines = [f"- {'.'.join(map(str, err['loc'])) or 'dados'}: {err['msg']}" for err in e.errors()[:20]]
        raise AppError("Dados inválidos. Nada foi salvo.\n" + "\n".join(lines), 422)


def merge(target: Any, patch: Any) -> Any:
    """JSON Merge Patch (RFC 7396): null remove, listas são trocadas inteiras."""
    if not isinstance(patch, dict):
        return patch
    result = dict(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merge(result.get(key), value)
    return result
