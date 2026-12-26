from __future__ import annotations

import re
import unicodedata


TRADE_IN_REASON = "Avaliação de aparelho usado para parte do pagamento"
TRADE_IN_NEGOTIATION_REPLY = (
    "Recebi sua mensagem. Vou encaminhar o atendimento para um atendente "
    "concluir a avaliação do aparelho."
)

TRADE_IN_FORM = """✅ Sim, compramos produtos da marca Apple, mediante avaliação. Favor preencher lista de avaliação (copie e cole com as respostas)

Qual modelo de iPhone?
R:
Gb:
Cor:

Se não for iPhone, informe qual produto Apple:
R:

Comprou ele novo ou semi novo?
R:

Acessórios que acompanham?
R:

Marcas de uso?
R:

Riscos na tela?
R:

Tem algo quebrado/defeituoso?
(Mesmo que simples informar qualquer anormalidade)
R:

Possui algo que já foi trocado ou feito algum reparo?
R:

É desbloqueado chip todas operadoras?
R:

Qual a % da Saúde da bateria? (Veja em Ajustes > Bateria > Saúde da bateria)
R:

Valor que pretende no seu usado? (Lembrando que precisamos de margem para revenda)
R:

Ainda tem garantia Apple? Se sim, quanto?
R:

Se puder mandar fotos agradecemos.
Com essas informações já podemos fazer uma avaliação prévia!!

Só avaliamos produtos da marca Apple. Após preencher, vou encaminhar o atendimento para um atendente concluir a avaliação."""

DOWNGRADE_MODEL_QUESTION = (
    "Fazemos downgrade sim! 😊 Qual modelo de iPhone você teria interesse em pegar?"
)
_TRADE_IN_FORM_FIELDS = TRADE_IN_FORM.partition("\n\n")[2]
DOWNGRADE_EVALUATION_REPLY = (
    f"{DOWNGRADE_MODEL_QUESTION} Para avaliarmos seu iPhone atual na troca, "
    "favor preencher lista de avaliação (copie e cole com as respostas):\n\n"
    + _TRADE_IN_FORM_FIELDS.replace(
        "Qual modelo de iPhone?", "Qual modelo de iPhone você tem atualmente?"
    )
)


PURCHASE_WITHOUT_TRADE_IN_REPLY = (
    "Entendi! Ent\u00e3o voc\u00ea quer comprar um aparelho novo. "
    "Qual modelo ou capacidade voc\u00ea procura? Posso verificar as op\u00e7\u00f5es dispon\u00edveis."
)
PARTS_BUYBACK_REPLY = (
    "N\u00e3o compramos pe\u00e7as avulsas. Compramos somente produtos completos da Apple, "
    "mediante avalia\u00e7\u00e3o."
)
NON_APPLE_TRADE_IN_REPLY = (
    "No momento, avaliamos para troca somente produtos da Apple. "
    "N\u00e3o aceitamos aparelhos de outras marcas na troca."
)
TRADE_IN_BRAND_POLICY_REPLY = (
    "Aceitamos somente produtos da Apple como parte do pagamento, mediante avaliação. "
    "Pode ser outro produto Apple além de iPhone."
)


def _normalize(value: str | None) -> str:
    plain = "".join(
        char for char in unicodedata.normalize("NFKD", value or "") if not unicodedata.combining(char)
    )
    normalized = re.sub(r"\s+", " ", plain).strip().lower()
    return re.sub(r"\bapegam(?= (?:meu |um |o )?iphones?\b)", "pegam", normalized)


_APPLE_PRODUCT_RE = re.compile(
    r"\b(?:iphone|ipad|macbook|airpods?|apple\s+watch|apple)\b",
    re.IGNORECASE,
)
_DEVICE_RE = re.compile(
    r"\b(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular(?:es)?|"
    r"aparelho(?:s)?|smartphone(?:s)?|telefone(?:s)?|usad(?:o|a)s?|"
    r"seminov(?:o|a)s?|apple|produto(?:s)?)\b",
    re.IGNORECASE,
)
_NON_APPLE_RE = re.compile(
    r"\b(?:samsung|galaxy|xiaomi|redmi|motorola|moto\s+g|android|"
    r"google\s+pixel|poco|realme|huawei|nokia)\b",
    re.IGNORECASE,
)

_NEGATION_RE = re.compile(
    r"\b(?:nao|nunca(?!\s+(?:foi\s+)?abert[oa]\b)|jamais|sem|nenhum|nenhuma)\b.{0,35}\b"
    r"(?:(?:troca|trocar|troco)(?!\s+(?:de\s+)?(?:pecas?|tela|bateria|"
    r"display|vidro|conector|camera|carcaca|microfone|alto\s+falante|"
    r"chip|flex|placa|componentes?))|vender|venda|vende-l[oa]s?|trade[- ]?in)\b",
    re.IGNORECASE,
)
_PAYMENT_METHOD_RE = re.compile(
    r"\b(?:dinheiro|pix|cartao|credito|debito|parcelado|parcelar|"
    r"a vista|avista|sinal)\b",
    re.IGNORECASE,
)
_STOCK_QUERY_RE = re.compile(
    r"\b(?:tem|possui|disponivel|estoque|vende)\b.{0,35}\b"
    r"(?:iphone|ipad|macbook|apple\s+watch|airpods?|celular|aparelho|"
    r"usado|seminovo)\b"
    # Buyers often name the model first, then ask whether it is still available.
    r"|\b(?:iphone|ipad|macbook|apple\s+watch|airpods?|celular|aparelho)\b"
    r".{0,100}\b(?:esta|ta|continua|segue)?\s*disponivel\b",
    re.IGNORECASE,
)
_EXPLICIT_STOCK_QUERY_RE = re.compile(
    r"\b(?:iphone|ipad|macbook|apple\s+watch|airpods?|celular|aparelho)\b"
    r".{0,80}\bque\s+(?:voces|vcs|loja)\s+(?:tem|possui|vende[m]?)\b"
    r".{0,20}\b(?:em\s+)?estoque\b"
    r"|\b(?:voces|vcs|loja)\s+(?:tem|possui|vende[m]?)\b.{0,35}"
    r"\b(?:iphone|ipad|macbook|apple\s+watch|airpods?|celular|aparelho|estoque)\b",
    re.IGNORECASE,
)
_CATALOG_PURCHASE_OBSERVATION_RE = re.compile(
    r"\b(?:gost(?:ei|aria)|compr\w*|presentear|olhadinha)\b",
    re.IGNORECASE,
)
_CATALOG_FUTURE_STOCK_RE = re.compile(
    r"\b(?:ate\s+la|mes\s+que\s+vem|disponivel|repor\w*)\b",
    re.IGNORECASE,
)
_CATALOG_OWNED_DEVICE_RE = re.compile(
    r"\b(?:meu|minha|meus|minhas)\s+(?:iphone|ipad|macbook|airpods?|"
    r"apple\s+watch|celular|aparelho|smartphone|telefone)\b"
    r"|\b(?:tenho|possuo|estou\s+com|to\s+com)\s+(?:um|uma)?\s*"
    r"(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular|aparelho|"
    r"smartphone|telefone)\b"
    r"|\b(?:troca\w*|parte\s+do\s+pagamento|como\s+entrada|"
    r"de\s+entrada|avaliar|avaliacao|aceitam|compram|pegam)\b",
    re.IGNORECASE,
)
_PARTS_RE = re.compile(
    r"\b(?:pecas?|tela|bateria|display|vidro|conector|camera|"
    r"carca\u00e7a|carcaca|microfone|alto\s+falante|chip|flex|placa|componente[s]?)\b",
    re.IGNORECASE,
)
_DEVICE_COMPONENT_REPAIR_RE = re.compile(
    r"\b(?:troca\w*|substitu\w*|consert\w*|repar\w*|manuten\w*|arrum\w*)\s+"
    r"(?:(?:so|somente|apenas)\s+)?(?:a|o|uma|um|de|do|da)?\s*"
    r"(?:pelicula|capa|case|tela|bateria|display|vidro|conector|camera|"
    r"carcaca|microfone|alto\s+falante|chip|numero|linha|cor)\b",
    re.IGNORECASE,
)
_EXPLICIT_COMPONENT_REPAIR_REQUEST_RE = re.compile(
    r"\b(?:troca(?:r|ndo)?|substitu\w*|consert\w*|repar\w*|arrum\w*)\s+"
    r"(?:(?:so|somente|apenas)\s+)?(?:a|o|uma|um|de|do|da)?\s*"
    r"(?:pelicula|capa|case|tela|bateria|display|vidro|conector|camera|"
    r"carcaca|microfone|alto\s+falante|chip|numero|linha|cor)\b",
    re.IGNORECASE,
)
_EXPLICIT_DEVICE_REPAIR_REQUEST_RE = re.compile(
    r"\b(?:quero|queria|gostaria|precis\w*|necessit\w*|pode|poderia|"
    r"consegue|conseguem|fazem?|quanto|qual\s+valor|onde|como)\b.{0,55}"
    r"\b(?:consert\w*|repar\w*|manuten\w*|arrum\w*|assistencia\s+tecnica)\b"
    r".{0,40}\b(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular|"
    r"aparelho|smartphone|telefone)\b"
    r"|\b(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular|aparelho|"
    r"smartphone|telefone)\b.{0,40}"
    r"\b(?:quero|queria|gostaria|precis\w*|necessit\w*|pode|poderia|"
    r"consegue|conseguem|fazem?|quanto|qual\s+valor|onde|como)\b.{0,30}"
    r"\b(?:consert\w*|repar\w*|manuten\w*|arrum\w*|assistencia\s+tecnica)\b",
    re.IGNORECASE,
)
_COMPONENT_REPLACEMENT_CONDITION_RE = re.compile(
    r"\bcom\s+(?:a\s+)?(?:troca\w*|substitu\w*)\s+"
    r"(?:(?:de|do|da)\s+)?"
    + _PARTS_RE.pattern,
    re.IGNORECASE,
)
_BUYBACK_VERB_RE = re.compile(
    r"\b(?:compr(?:a|am|amos)|peg(?:a|am|amos|ando|aria|ariam|em|uem)|pegm|aceit(?:a|am|amos)|"
    r"receb(?:e|em|emos)|avali(?:a|am|amos))\b",
    re.IGNORECASE,
)
_STORE_BUYBACK_SUBJECT_RE = re.compile(
    r"\b(?:voce|voces|vcs|loja|a loja|cwb\.iphones)\b.{0,40}\b"
    r"(?:compram|compra|comprar|pegam|pegm|pegem|peguem|aceitam|recebem|avaliam)\b",
    re.IGNORECASE,
)
_PAYMENT_METHOD_ACCEPTANCE_RE = re.compile(
    r"\b(?:qual|quais)\s+(?:forma[s]?|metodo[s]?|meio[s]?)\s+de\s+pagamento"
    r"\s+(?:(?:voc[eê]s|vcs|a\s+loja)\s+)?aceitam?\b"
)
_STORE_TRADE_IN_SERVICE_QUESTION_RE = re.compile(
    r"(?:\b(?:voces|vcs|voce|a loja|loja|cwb\.iphones)\b.{0,35}\b"
    r"(?:troca(?:m|mos)?|faz(?:em|emos)\s+(?:(?:a|uma)\s+)?trocas?)\b"
    r"|\b(?:trocam|trocamos|fazem\s+(?:(?:a|uma)\s+)?trocas?)\b)\s+"
    r"(?:(?:de|do|da|um|uma|o|a|os|as)\s+)?"
    r"(?:iphones?|ipads?|macbooks?|airpods?|apple\s+watch(?:es)?|"
    r"celulares?|aparelhos?|smartphones?|telefones?)\b",
    re.IGNORECASE,
)
_PARTS_BUYBACK_OBJECT_RE = re.compile(
    _BUYBACK_VERB_RE.pattern
    + r".{0,20}(?:(?:so|somente|apenas)\s+)?(?:(?:a|o|uma|um)\s+)?"
    + _PARTS_RE.pattern,
    re.IGNORECASE,
)
_EXPLICIT_PART_ONLY_OFFER_RE = re.compile(
    r"\b(?:so|somente|apenas)\s+(?:(?:a|o|uma|um|da|do|de)\s+)?"
    + _PARTS_RE.pattern,
    re.IGNORECASE,
)
_PRICE_BUYBACK_RE = re.compile(
    r"\b(?:voce|voces|vcs|a\s+loja)\s+(?:paga|pagam|pagaria|pagariam)\s+"
    r"quanto\s+(?:em|no|na|num|numa|pelo|pela|por)\b|"
    r"\b(?:quantos?|qual\s+(?:o\s+)?valor)\s+(?:voce|voces|vcs|a\s+loja)\s+"
    r"(?:estao\s+)?(?:pagando|paga|pagam|pagaria|pagariam)\s+"
    r"(?:em|no|na|num|numa|pelo|pela|por)\b"
    r"|\bquantos?\s+(?:dari\w*|paga|pagam|pagari\w*|pegari\w*)\s+"
    r"(?:em|no|na|num|numa|pelo|pela|por)\b"
    r"|\b(?:preco|valor)\s+(?:que\s+)?(?:voces|vcs|a\s+loja)\s+"
    r"(?:estao\s+)?(?:pagando|paga|pagam|pagaria|pagariam)\s+"
    r"(?:em|no|na|num|numa|pelo|pela|por)\b",
    re.IGNORECASE,
)
_OFFERED_IPHONE_VALUE_FOLLOWUP_RE = re.compile(
    r"\b(?:e|tenho|seria)\s+(?:um\s+)?(?:iphone\s*)?\d{1,2}\s+"
    r"(?:pro(?:\s+max)?|max|plus|mini|e|se)\b[^?\n]{0,100}"
    r"\bvalor\s+que\s+(?:voces|vcs|a\s+loja)\s+(?:paga(?:m)?|pagariam?)\b"
)
_BUYBACK_FOR_UPGRADE_RE = re.compile(
    r"\bpor\s+quant(?:o|os)\s+(?:que\s+)?(?:voces|vcs|(?:a\s+)?loja)\b"
    r".{0,35}\b(?:peg\w*|pag\w*|dari\w*)\b.{0,45}"
    r"\b(?:para|pra)\s+(?:pegar|comprar|trocar)\s+(?:(?:um|uma)\s+)?outro\b",
    re.IGNORECASE,
)
_DEVICE_CREDIT_TOWARD_IPHONE_RE = re.compile(
    r"\bquanto\s+(?:(?:ele|ela|isso|o\s+aparelho)\s+)?"
    r"abat(?:e|eria)\s+(?:no\s+(?:valor|preco)\s+d[eo]\s+|"
    r"n[eo]\s+)iphone\s*\d{1,2}\b",
)
_NON_APPLE_EXCHANGE_RE = re.compile(
    r"\b(?:na\s+troca|para\s+troca|parte\s+do\s+pagamento|"
    r"como\s+entrada|de\s+entrada|retoma\w*|retomar)\b",
    re.IGNORECASE,
)
_TRADE_IN_DEVICE_OFFER_VERB_RE = re.compile(
    r"\b(?:aceit\w*|peg\w*|receb\w*|avali\w*|compram|compramos)\b",
    re.IGNORECASE,
)
_TRADE_IN_DEVICE_MENTION_RE = re.compile(
    rf"(?P<apple>{_APPLE_PRODUCT_RE.pattern})|"
    rf"(?P<non_apple>{_NON_APPLE_RE.pattern})",
    re.IGNORECASE,
)
_OWNED_NON_APPLE_DEVICE_RE = re.compile(
    r"\b(?:meu|minha|meus|minhas|tenho|possuo|estou\s+com|to\s+com)\b"
    r"(?:(?!\b(?:iphone|ipad|macbook|airpods?|apple\s+watch|apple)\b).){0,25}"
    + _NON_APPLE_RE.pattern,
    re.IGNORECASE,
)
_PURCHASE_TARGET_DEVICE_RE = re.compile(
    r"\b(?:na\s+compra|para\s+comprar|pra\s+comprar|comprar)\b.{0,30}"
    + _APPLE_PRODUCT_RE.pattern,
    re.IGNORECASE,
)
# Informal messages often put the percentage after the battery sentence:
# "a bateria ... acho que tá em 82%".
_COMPLETE_DEVICE_DETAIL_RE = re.compile(
    r"\b(?:caixa|caixinha|mes(?:es)?\s+de\s+uso|uso|impecavel|perfeito|"
    r"estado|saude\s+(?:da\s+)?bateria)\b"
    r"|\bperfeit[oa]s?\s+condi(?:cao|coes)\b"
    r"|\b\d{1,3}\s*%\s*(?:(?:de|da)\s*)?bateria\b"
    r"|\b\d{1,3}\s*%\s*(?:de\s+)?saude\s+(?:(?:da|de)\s+)?bateria\b"
    r"|\b\d{1,3}\s+(?:de\s+)?saude\s+(?:(?:da|de)\s+)?bateria\b"
    r"|\b\d{1,3}\s+(?:de\s+)?bateria\b"
    r"|\bbateria\s*(?:de|em|com)?\s*(?:\d{1,3}\s*%(?![\w%])|\b(?:boa|ruim)\b)"
    r"|\bbateria\b.{0,20}\b(?:esta|ta)\s+\d{1,3}\s*%(?!\d)"
    r"|\b(?:em|com)\s+\d{1,3}\s*%(?!\d)",
    re.IGNORECASE,
)
_BOX_INCLUSION_PHRASE_RE = re.compile(
    r"\b(?:vem|acompanha|inclui)\b.{0,24}\bcaix(?:a|inha)\b"
    r"|\bcaix(?:a|inha)\b.{0,24}\b(?:vem|acompanha|inclui)\b",
    re.IGNORECASE,
)
_BOX_INCLUSION_QUESTION_LEAD_RE = re.compile(
    r"^\s*(?:(?:oi|ola|e)\s*[,!]*\s*)?"
    r"(?:esse|essa|este|esta|ele|ela|vem|acompanha|inclui|tem|"
    r"(?:voce|voces|vcs?)\s+(?:sabe|sabem)\s+se)\b",
    re.IGNORECASE,
)
_OWNED_BOX_DEVICE_RE = re.compile(
    r"\b(?:tenho|possuo|estou\s+com|to\s+com|comprei)\s+"
    r"(?:(?:um|uma|o|a)\s+)?(?:iphone|ipad|macbook|celular|aparelho)\b"
    r"|\b(?:meu|minha|meus|minhas)\s+"
    r"(?:iphone|ipad|macbook|celular|aparelho)\b",
    re.IGNORECASE,
)
_STORE_BUYBACK_WITH_BARE_IPHONE_MODEL_RE = re.compile(
    r"\b(?:voces|vcs|loja|a loja|cwb\.iphones)\b.{0,40}"
    + _BUYBACK_VERB_RE.pattern
    + r".{0,20}\b(?:o|um|meu)?\s*(?:iphone\s*)?(?:[6-9]|1[0-7])\b"
    r"(?!\s*(?:anos?|gb|tb)\b)",
    re.IGNORECASE,
)
_BARE_OWNED_IPHONE_MODEL_RE = re.compile(
    r"\b(?:o\s+)?meu\s+(?:e\s+(?:o\s+)?)?(?:iphone\s*)?"
    r"(?:[6-9]|1[0-7])\b",
    re.IGNORECASE,
)
_BATTERY_PERCENT_AFTER_BATTERY_RE = re.compile(
    r"\bbateria\b.{0,35}\b(?:esta|ta|com|em)?\s*\d{1,3}\s*%(?!\d)",
    re.IGNORECASE,
)
_REPLACED_DEVICE_COMPONENT_DETAIL_RE = re.compile(
    r"\b(?:bateria|tela|display|vidro|conector|camera|carcaca|microfone|"
    r"alto\s+falante|chip|flex|placa)\b.{0,25}"
    r"\b(?:trocad[oa]s?|substituid[oa]s?)\b",
    re.IGNORECASE,
)


def _has_abbreviated_iphone_buyback_profile(text: str) -> bool:
    """Recognize an owned bare iPhone model described for evaluation."""
    normalized = _normalize(text)
    has_owned_bare_model_buyback_profile = bool(
        _OWNED_NUMBERED_IPHONE_RE.search(normalized)
        and _BUYBACK_VERB_RE.search(normalized)
        and _COMPLETE_DEVICE_DETAIL_RE.search(normalized)
        and not _PARTS_BUYBACK_OBJECT_RE.search(normalized)
        and not _EXPLICIT_PART_ONLY_OFFER_RE.search(normalized)
    )
    has_battery_health_profile = bool(
        re.search(r"\b(?:comprei|tenho|possuo|meu|minha)\b", normalized)
        and _BATTERY_PERCENT_AFTER_BATTERY_RE.search(normalized)
    )
    has_replaced_component_profile = bool(
        _BARE_OWNED_IPHONE_MODEL_RE.search(normalized)
        and _REPLACED_DEVICE_COMPONENT_DETAIL_RE.search(normalized)
    )
    return bool(
        (
            (
                _STORE_BUYBACK_WITH_BARE_IPHONE_MODEL_RE.search(normalized)
                and (has_battery_health_profile or has_replaced_component_profile)
            )
            or has_owned_bare_model_buyback_profile
        )
        and not _NON_APPLE_RE.search(normalized)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
        and not _NEGATION_RE.search(normalized)
    )


_BARE_IPHONE_MODEL_RE = re.compile(
    r"\b(?:iphone\s*)?\d{1,2}\s+(?:pro(?:\s+max)?|max|plus|mini|e|se)\b",
    re.IGNORECASE,
)
_BARE_IPHONE_BUYBACK_QUESTION_RE = re.compile(
    _BUYBACK_VERB_RE.pattern
    + r"\s+(?:(?:um|uma|o|a)\s+)?(?:iphone\s*)?\d{1,2}\s+"
    + r"(?:pro(?:\s+max)?|max|plus|mini|e|se)\b",
    re.IGNORECASE,
)
_CONTEXTUAL_IPHONE_BUYBACK_PRICE_RE = re.compile(
    r"\b(?:pega|pegam|pegaria|pegariam)\s+(?:(?:o|meu)\s+)?"
    r"(?:iphone\s*)?(?P<model>\d{1,2})\s+"
    r"(?:pro(?:\s+max)?|max|plus|mini|e|se)\b.{0,40}"
    r"\bpor\s+quant(?:o|os)\b",
    re.IGNORECASE,
)
_BARE_MODEL_EXCHANGE_RE = re.compile(
    r"\b(?:na|para)\s+troca\b.{0,20}\b(?:um|uma)\s+\d{1,2}\b",
    re.IGNORECASE,
)
_BARE_MODEL_EXCHANGE_OFFER_RE = re.compile(
    r"\b(?:aceita(?:m)?|peg(?:a|am|amos)|pegm|receb(?:e|em|emos)|"
    r"avali(?:a|am|amos))\b.{0,55}"
    r"\b(?:iphone\s*)?\d{1,2}\s+(?:pro(?:\s+max)?|max|plus|mini|e|se)\b"
    r".{0,80}\b(?:parte\s+do\s+pagamento|como\s+entrada|de\s+entrada|"
    r"entrada|na\s+troca|para\s+troca|troca|trocar\s+(?:por|para|pra|pro|pelo|pela)"
    r"\s+(?:(?:um|uma|o|a)\s+)?(?:iphone\s*)?\d{1,2})\b",
    re.IGNORECASE,
)
_BARE_MODEL_ENTRY_OFFER_RE = re.compile(
    _TRADE_IN_DEVICE_OFFER_VERB_RE.pattern
    + r"\s+(?:(?:(?:o|a)\s+)?(?:meu|minha)\s+|(?:um|uma|o|a)\s+)?"
    + r"(?:iphone\s*)?(?:[6-9]|1[0-8])\s+(?:de|como)\s+entrada\b",
    re.IGNORECASE,
)
_OWNED_IPHONE_ENTRY_GIVE_OFFER_RE = re.compile(
    r"\b(?:eu\s*)?tenho\s+(?:(?:um|uma|o|a)\s+)?iphone\s*\d{1,2}\b"
    r".{0,50}\b(?:para|pra)\s+dar\s+(?:de|como)\s+entrada\b",
    re.IGNORECASE,
)
_DEVICE_AS_ENTRY_RE = re.compile(
    r"\b(?:aceita(?:m)?|peg(?:a|am|amos)|receb(?:e|em|emos))\s+"
    r"(?:(?:o|a)\s+)?(?:meu|minha)\s+"
    r"(?:(?:iphone|celular|aparelho|telefone|smartphone)\s+)?na\s+volta\b",
    re.IGNORECASE,
)
_CONTEXTUAL_OWNED_APPLE_DEVICE_GIVE_OFFER_RE = re.compile(
    r"\b(?:quer(?:ia|o)|gostaria\s+de|pretendo|vou)\s+dar\s+"
    r"(?:(?:os?|as?)\s+)?(?:meu|minha|meus|minhas)\s+"
    r"(?:iphones?|ipads?|macbooks?|airpods?|apple\s+watches?)\b",
    re.IGNORECASE,
)
_OWNED_NUMBERED_IPHONE_RE = re.compile(
    r"(?:\b(?:tenho|possuo|estou\s+com|to\s+com)\b\s+"
    r"(?:(?:um|uma|o|a|este|esta|esse|essa|aquele|aquela)\s+)?"
    r"|\b(?:meu|minha)\s+)"
    r"(?:iphone\s*)?\d{1,2}\b",
    re.IGNORECASE,
)
_STORE_PURCHASED_IPHONE_PROFILE_RE = re.compile(
    r"\b(?:peguei|comprei|adquiri)\s+(?:(?:aqui|ai)\s+)?(?:com|de)\s+"
    r"(?:voces?|vcs?)\b.{0,35}\b(?:iphone\s*)?\d{1,2}\s+"
    r"(?:pro(?:\s+max)?|max|plus|mini|e|se)\b",
    re.IGNORECASE,
)
_OWNED_APPLE_DEVICE_REFERENCE_RE = re.compile(
    r"\b(?:tenho|possuo|estou\s+com|to\s+com)\s+"
    r"(?:(?:um|uma|o|a|\d+)\s+)?"
    r"(?:(?:aparelho|celular|smartphone|telefone)\s+)?"
    r"(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b"
    r"|\b(?:meu|minha|meus|minhas)\s+"
    r"(?:(?:aparelho|celular|smartphone|telefone)\s+)?"
    r"(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b",
    re.IGNORECASE,
)
_OWNED_BARE_IPHONE_VARIANT_RE = re.compile(
    r"\b(?:(?:tenho|possuo|estou\s+com|to\s+com)\s+(?:um|uma|o|a)?\s*"
    r"|(?:meu|minha)\s+)(?:iphone\s*)?\d{1,2}\s+"
    r"(?:pro(?:\s+max)?|max|plus|mini|e|se)\b",
    re.IGNORECASE,
)
_CONTEXTUAL_BARE_MODEL_TRADE_OFFER_RE = re.compile(
    r"\b(?:tenho|possuo|estou\s+com|to\s+com)\s+(?:um|uma|o|a)?\s*"
    r"(?:iphone\s*)?\d{1,2}\b.{0,45}\b"
    r"(?:na\s+troca|para\s+troca|para\s+trocar|pra\s+trocar|"
    r"parte\s+do\s+pagamento|"
    r"como\s+entrada|de\s+entrada)\b",
    re.IGNORECASE,
)
_CONTEXTUAL_BARE_MODEL_PART_VALUE_OFFER_RE = re.compile(
    _BUYBACK_VERB_RE.pattern
    + r".{0,25}\b(?:(?:o|a|meu|minha)\s+(?:iphone\s*)?|iphone\s*)"
    + r"(?:[6-9]|1[0-8])\b.{0,50}\bparte\s+do\s+valor\b",
    re.IGNORECASE,
)
_IMPLICIT_UPGRADE_TARGET_RE = re.compile(
    r"\b(?:(?:estou\s+)?querendo|quer(?:ia|o)|gostaria\s+de|pretendo)\b\s+"
    r"(?:trocar\s+(?:por|para|pra|pro|pelo|pela)\s+)?"
    r"(?:o|a|um|uma)?\s*"
    r"(?:iphone\s*)?\d{1,2}\s+(?:pro(?:\s+max)?|max|plus|mini|e|se)\b",
    re.IGNORECASE,
)
_IMPLICIT_EXCHANGE_TARGET_RE = re.compile(
    r"\b(?:quer(?:ia|o)|gostaria\s+de|pretendo)\b.{0,25}"
    r"\btrocar\s+por\s+(?:um|uma)?\s*(?:iphone\s*)?\d{1,2}\b",
    re.IGNORECASE,
)
_DETAILED_IPHONE_EXCHANGE_OFFER_RE = re.compile(
    r"\b(?:quer(?:ia|o)|gostaria de|pretendo)\b.{0,25}\btrocar\b"
    r"(?P<offered_devices>.{1,180}?)"
    r"\b(?:por|pra|para)\s+(?:um|uma)?\s*(?:iphone\s*)?\d{1,2}\b",
    re.IGNORECASE,
)
# Bulk exchange quotes can list quantities and models without first-person
# ownership or a battery percentage.
_MULTI_DEVICE_TRADE_PRICE_RE = re.compile(
    r"\b(?:qual|quanto|melhor|valores?|precos?|pesquisa)\b.{0,90}"
    r"\btroca\s+de\s+\d+\s+(?:iphone\s*)?\d{1,2}\s+"
    r"(?:pro(?:\s+max)?|max|plus|mini|e|se)\b"
    r".{0,120}\bpor\s+\d+\s+(?:iphone\s*)?\d{1,2}\s+"
    r"(?:pro(?:\s+max)?|max|plus|mini|e|se)\b",
    re.IGNORECASE,
)
_IMPLICIT_OWNED_EXCHANGE_TARGET_RE = re.compile(
    r"\b(?:penso\s+em|estou\s+pensando\s+em|quer(?:ia|o)|"
    r"gostaria\s+de|pretendo)\b.{0,80}"
    r"\btrocar\s+(?:por|para|pra|pro|pelo|pela)\s+"
    r"(?:(?:um|uma|outro|outra|o|a)\s+)?(?:iphone\s*)?\d{1,2}"
    r"(?:\s+(?:pro(?:\s+max)?|max|plus|mini|e|se))?\b",
    re.IGNORECASE,
)
_IMPLICIT_GENERIC_UPGRADE_RE = re.compile(
    r"\b(?:quer(?:ia|o)|gostaria\s+de|pretendo)\b.{0,20}"
    r"\btrocar\s+por\s+(?:um|uma|outro|outra)?\s*(?:modelo\s+)?mais\s+nov\w*\b",
    re.IGNORECASE,
)
_IMPLICIT_SIZE_DOWN_EXCHANGE_RE = re.compile(
    r"\b(?:quer(?:ia|o)|gostaria\s+de|pretendo)\b.{0,35}"
    r"\btroca(?:r)?\b.{0,35}\bmenor(?:es)?\b",
    re.IGNORECASE,
)
_IMPLICIT_MODEL_EXCHANGE_RE = re.compile(
    r"\b(?:quer(?:ia|o)|gostaria\s+de|pretendo)\b.{0,80}"
    r"\btroca(?:r)?\s+(?:o|a|um|uma)?\s*(?:meu|minha)?\s*"
    r"(?:iphone\s*)?\d{1,2}\s+(?:pro(?:\s+max)?|max|plus|mini|e|se)\b"
    r".{0,20}\b(?:por|pra|para|pro|bo)\b\s*"
    r"(?:um|uma|outro|outra)?\s*(?:iphone\s*)?\d{1,2}\s+"
    r"(?:pro(?:\s+max)?|max|plus|mini|e|se)\b",
    re.IGNORECASE,
)
_TRADE_UP_MODEL = r"\d{1,2}(?:\s*(?:pro\s*max|pro|max|plus|mini|air)|e|se)?"
_VALUED_IPHONE_TRADE_TARGET_RE = re.compile(
    r"\b(?:peg(?:a|am)\s+por\s+quanto|quanto\s+(?:voc[eê]s?\s+)?peg(?:a|am))\s+"
    rf"(?:(?:o|um|meu)\s+)?iphone\s*{_TRADE_UP_MODEL}\b"
    r"[^\n?]{0,160}?\bna\s+troca\s+(?:de|por)\s+"
    rf"(?:(?:um|o)\s+)?iphone\s*(?P<target_model>{_TRADE_UP_MODEL})\b",
    re.IGNORECASE,
)
_BARE_TRADE_TARGET_STORAGE_RE = re.compile(
    r"^(?P<capacity>64|128|256|512|1024|2048)(?=\s|[,.!?]|$)"
    r"(?!\s*(?:[gt]\b|gb\b|tb\b|%))",
    re.IGNORECASE,
)
_EXPLICIT_OWNED_IPHONE_TRADE_TARGET_RE = re.compile(
    r"\btrocar\s+(?:(?:o|a)\s+)?(?:meu|minha)\s+(?:iphone\s*)"
    rf"(?P<owned_model>{_TRADE_UP_MODEL}).{{0,24}}?\b(?:por|para|pra)\s+"
    rf"(?:(?:um|uma|o|a)\s+)?(?:iphone\s*)?(?P<target_model>{_TRADE_UP_MODEL})\b",
    re.IGNORECASE,
)
_OWNED_IPHONE_DIFFERENCE_TARGET_RE = re.compile(
    r"\b(?:tenho|possuo|estou\s+com|t[oô]\s+com)\s+(?:(?:um|o|meu)\s+)?iphone\s*"
    r"(?:(?:branc[oa]|pret[oa]|azul|rosa|verde|prata|rox[oa]|vermelh[oa])\s+)?"
    rf"{_TRADE_UP_MODEL}\b(?!\s*%)"
    r"[^?]{0,180}?\bquanto\s+(?:eu\s+)?(?:(?:teria|tenho)\s+que\s+)?"
    r"dar\s+de\s+volta\s+(?:pro|pra|para|pelo)\s+"
    rf"(?:(?:um|o)\s+)?(?:iphone\s*)?(?P<target_model>{_TRADE_UP_MODEL})\b"
    r"(?!\s*%)",
    re.IGNORECASE,
)
_OWNED_IPHONE_UPGRADE_TARGET_RE = re.compile(
    r"\b(?:tenho|possuo|estou\s+com|t[oô]\s+com)\s+"
    rf"(?:(?:um|o)\s+)?(?:iphone\s*)?{_TRADE_UP_MODEL}\b"
    r"\s*[,;]?\s+e\s+(?:quer(?:ia|o)|gostaria\s+de|pretendo)\s+"
    r"(?P<upgrade>(?:mudar|trocar)\s+(?:por|para|pra|pro|pelo)\s+)?"
    rf"(?:(?:um|o)\s+)?(?:iphone\s*)?(?P<target_model>{_TRADE_UP_MODEL})\b",
    re.IGNORECASE,
)
_PERSONAL_PHONE_EXCHANGE_RE = re.compile(
    r"\b(?:quer(?:ia|o)|gostaria\s+de|pretendo)\s+"
    r"(?:trocar|tocar)\s+(?:o\s+)?meu\s+(?:celular|iphone|aparelho)\b",
)
_TRADE_STORAGE = r"\d{1,4}\s*(?:gb|tb)\b"
_OFFERED_PHONE_WITH_STORAGE = (
    rf"(?:um\s+)?(?:iphone\s*)?{_TRADE_UP_MODEL}\b\s+(?:de\s+)?{_TRADE_STORAGE}"
)
_STOCK_BEFORE_TRADE_RE = re.compile(
    rf"\btem\s+(?:o\s+)?(?:iphone\s*)?(?P<model>{_TRADE_UP_MODEL})\b"
    rf"\s+(?:de\s+)?(?P<size>{_TRADE_STORAGE})"
    rf"(?:[?,\s]+(?:e|ou)\s+(?:de\s+)?(?P<other>{_TRADE_STORAGE}))?"
    rf"[?!.;,\s]+tenho\s+{_OFFERED_PHONE_WITH_STORAGE}"
    rf"(?:\s+e\s+{_OFFERED_PHONE_WITH_STORAGE})?"
    r"\s+(?:pra|para|na)\s+troca\b",
)
_TARGET_FIRST_AVAILABLE_TRADE_IN_RE = re.compile(
    rf"\b(?:iphone\s*)?(?P<target_model>{_TRADE_UP_MODEL})\b"
    r"(?P<target_details>.{0,60}?)\b(?:esta|ta|continua|segue)\s+disponivel\b"
    r".{0,120}?\b(?:dando|dar|entregando|entregar|passando|passar|"
    r"oferecendo|oferecer|usando|usar)\b"
    r".{0,25}\b(?:(?:um|uma|o|a)\s+)?(?:(?:meu|minha)\s+)?"
    r"(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b",
    re.IGNORECASE,
)
_IMPLICIT_UPGRADE_DETAIL_RE = re.compile(
    r"\b(?:\d{2,4}\s*(?:gb|tb)|bateria|tela|face\s*id|funcion\w*|original)\b",
    re.IGNORECASE,
)
_IMPLICIT_DEVICE_DISCOUNT_RE = re.compile(
    r"\b(?:descont\w*|abatimento|promoc\w*)\b.{0,50}"
    r"\b(?:dar|entregar|usar|oferecer|passar)\b.{0,25}"
    r"\b(?:meu|minha|o|a)?\s*(?:celular|aparelho|iphone|smartphone|telefone)\b"
    r".{0,15}\b(?:antigo|usado|velho)\b"
    r"|\b(?:dar|entregar|usar|oferecer|passar)\b.{0,25}"
    r"\b(?:meu|minha|o|a)?\s*(?:celular|aparelho|iphone|smartphone|telefone)\b"
    r".{0,50}\b(?:descont\w*|abatimento|promoc\w*)\b",
    re.IGNORECASE,
)
_IMPLICIT_DEVICE_DISCOUNT_QUOTE_RE = re.compile(
    r"\b(?:quanto|qual)\b.{0,25}\b(?:descont\w*|abatimento)\b"
    r".{0,35}\b(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b",
    re.IGNORECASE,
)
_DEVICE_EVALUATION_CONDITION_RE = re.compile(
    r"\b(?:sem\s+(?:marcas?\s+de\s+uso|defeit\w*|avarias?|"
    r"riscos?|arranh\w*|problemas?)|"
    r"(?:nenhum|nenhuma)\s+(?:defeit\w*|avaria\w*|problema\w*)|"
    r"\d{1,3}\s*%\s*(?:de\s*)?(?:bateria|saude))\b|"
    r"\bbateria\s*(?:de|em|com)?\s*\d{1,3}\s*%(?!\d)",
    re.IGNORECASE,
)
_IMPLICIT_DEVICE_ENTRY_RE = re.compile(
    r"\bdando\b.{0,25}\b(?:o|a|um|uma)?\s*(?:meu|minha)\b"
    r".{0,180}\b(?:na\s+volta|volta|diferenc\w*|troco)\b",
    re.IGNORECASE,
)
_CONTEXTUAL_DEVICE_ENTRY_FOLLOWUP_RE = re.compile(
    r"\b(?:peg\w*|aceit\w*|receb\w*|fic\w*|dar\w*|pass\w*)\b"
    r".{0,45}\b(?:ele|ela|isso|esse|essa)\b"
    r".{0,45}\b(?:volta|diferenc\w*|troco|entrada|pagamento)\b",
    re.IGNORECASE,
)
_PRICE_DIFFERENCE_FOLLOWUP_RE = re.compile(
    r"\b(?:quanto\s+de\s+volta\b|"
    r"qual\s+(?:o\s+)?valor\s+(?:de\s+)?volta\b)",
    re.IGNORECASE,
)
_BARE_MODEL_ENTRY_FOLLOWUP_RE = re.compile(
    r"\b(?:dar|der|dou|daria|entregar|passar|usar)\s+o\s+\d{1,2}\s+"
    r"(?:de|como)\s+entrada\b",
    re.IGNORECASE,
)
_GENERIC_TRADE_IN_FOLLOWUP_RE = re.compile(
    r"\b(?:troca(?:r)?\s+(?:por|para|pra|pro|num|no)|na\s+troca|"
    r"base\s+(?:de|para|pra)\s+troca|"
    r"parte\s+do\s+(?:pagamento|valor)|como\s+entrada|de\s+entrada)\b",
    re.IGNORECASE,
)
_GENERIC_TRADE_IN_ENTRY_QUESTION_RE = re.compile(
    r"\b(?:aceit\w*|peg\w*|receb\w*)\b.{0,35}"
    r"\b(?:outro|outra)\b.{0,35}"
    r"\b(?:como\s+entrada|de\s+entrada|(?:na|em)\s+troca|"
    r"(?:como\s+)?(?:uma\s+|alguma\s+)?parte\s+"
    r"(?:(?:do|de)\s+)?(?:pagamento|valor))\b",
    re.IGNORECASE,
)
_EXPLICIT_TRADE_IN_EVALUATION_REQUEST_RE = re.compile(
    r"\b(?:encaminh\w*|envi\w*|mand\w*)\b.{0,35}\b"
    r"(?:(?:meu|minha|meus|minhas|o|a|um|uma)\s+)?"
    r"(?:iphone|ipad|macbook|airpods?|apple\s+watch|celulares?|aparelhos?|"
    r"smartphones?|telefones?)\b.{0,35}\b(?:para|pra)\s+(?:uma\s+)?avali\w*\b",
    re.IGNORECASE,
)
_TRADE_IN_FORM_REQUEST_RE = re.compile(
    r"\b(?:manda\w*|envia\w*|passa\w*|encaminha\w*|receb\w*)\b"
    r".{0,45}\b(?:formulario|lista\s+de\s+avaliacao)\b|"
    r"\b(?:formulario|lista\s+de\s+avaliacao)\b.{0,45}"
    r"\b(?:manda\w*|envia\w*|passa\w*|encaminha\w*|receb\w*)\b",
    re.IGNORECASE,
)
_TRADE_IN_FORM_FIELDS_QUESTION_RE = re.compile(
    r"\bqual(?:\s+(?:e|seria))?\s+(?:lista|formulario)\b|"
    r"\b(?:quais?|que)\s+(?:sao\s+)?(?:os?\s+)?"
    r"(?:dados|informacoes|campos|itens)\b|"
    r"\bo\s+que\s+(?:preciso|precisa|devo)\s+(?:preencher|informar|enviar)\b",
    re.IGNORECASE,
)
_TRADE_IN_FORM_PENDING_CONTEXT_RE = re.compile(
    r"\b(?:lista|formulario)\s+de\s+avaliacao\b.{0,70}"
    r"\b(?:preench\w*|dados|respostas|informacoes)\b|"
    r"\b(?:preench\w*|dados\s+solicitados)\b.{0,70}"
    r"\b(?:lista|formulario)\s+de\s+avaliacao\b",
    re.IGNORECASE,
)
_PENDING_TRADE_IN_FORM_SEND_REQUEST_RE = re.compile(
    r"^(?:(?:voce\s+)?(?:pode|consegue|poderia)\s+)?"
    r"(?:me\s+)?(?:envi\w*|mand\w*|pass\w*|encaminh\w*|repass\w*)"
    r"(?:\s+(?:(?:a|essa|esta|o|esse|este)\s+)?"
    r"(?:lista(?:\s+de\s+avaliacao)?|formulario(?:\s+de\s+avaliacao)?|ela)|"
    r"\s+(?:por\s+favor|pfv))?"
    r"(?:\s+(?:por\s+favor|pfv|para\s+mim|pra\s+mim))?"
    r"[.!?,\s]*$",
    re.IGNORECASE,
)
_SOFTWARE_UPGRADE_CONTEXT_RE = re.compile(
    r"\b(?:ios|ipados|software|firmware|app|aplicativo|"
    r"sistema(?:\s+operacional)?)\b",
    re.IGNORECASE,
)
_DOWNGRADE_REQUEST_RE = re.compile(r"\bdown[\s-]?grade\w*\b", re.IGNORECASE)
_CONTEXTUAL_DEVICE_UPGRADE_REQUEST_RE = re.compile(
    r"\bupgrade\b.{0,45}\b(?:aparelho|celular|iphone|smartphone|telefone)\b"
    r"|\b(?:aparelho|celular|iphone|smartphone|telefone)\b.{0,45}\bupgrade\b",
    re.IGNORECASE,
)
_CONTEXTUAL_OWNED_BARE_IPHONE_PROFILE_RE = re.compile(
    r"\b(?:meu|minha)\s+(?:aparelho|celular|smartphone|telefone)\b"
    r".{0,28}\b(?:e|eh)\s+(?:(?:um|uma|o|a)\s+)?"
    r"(?:iphone\s*)?\d{1,2}\s+(?:pro(?:\s+max)?|max|plus|mini|e|se)\b",
    re.IGNORECASE,
)
_COMPACT_OWNED_IPHONE_VARIANT_RE = re.compile(
    r"\b(?:(?:tenho|possuo|estou\s+com|to\s+com)\s+(?:um|uma|o|a)?\s*|"
    r"(?:meu|minha)\s+)(?:iphone\s*)?\d{1,2}(?:e|se)\b",
    re.IGNORECASE,
)


def _has_explicit_device_exchange_context(text: str) -> bool:
    return bool(
        _NON_APPLE_EXCHANGE_RE.search(text)
        or _GENERIC_TRADE_IN_FOLLOWUP_RE.search(text)
        or _EXPLICIT_OWNED_IPHONE_TRADE_TARGET_RE.search(text)
        or re.search(
            r"\b(?:troca\s+de\s+celular|diferenc\w*|troco|"
            r"trocar\s+(?:por|para|pra|pro|pelo|pela))\b",
            text,
        )
    )


def _has_store_purchased_iphone_profile(text: str) -> bool:
    normalized = _normalize(text)
    return bool(
        _STORE_PURCHASED_IPHONE_PROFILE_RE.search(normalized)
        and re.search(r"\b\d{1,4}\s*(?:gb|tb)\b", normalized)
        and _DEVICE_EVALUATION_CONDITION_RE.search(normalized)
        and not _NON_APPLE_RE.search(normalized)
    )


def trade_in_catalog_target(
    text: str | None,
    history: list[dict[str, str]] | None = None,
) -> str | None:
    """Extract the target iPhone when a customer explicitly offers theirs to trade."""
    normalized = _normalize(text)
    if _NEGATION_RE.search(normalized):
        return None
    raw_text = text or ""
    valued_trade = _VALUED_IPHONE_TRADE_TARGET_RE.search(raw_text)
    match = _EXPLICIT_OWNED_IPHONE_TRADE_TARGET_RE.search(raw_text) or valued_trade
    if not match and not _NON_APPLE_RE.search(normalized):
        match = _OWNED_IPHONE_DIFFERENCE_TARGET_RE.search(raw_text)
    upgrade = _OWNED_IPHONE_UPGRADE_TARGET_RE.search(raw_text) if not match else None
    if upgrade and not _NON_APPLE_RE.search(normalized):
        previous_user = _normalize(next(
            (
                entry.get("content")
                for entry in reversed(history or [])
                if entry.get("role") == "user"
            ),
            None,
        ))
        if (
            upgrade.group("upgrade")
            or _PERSONAL_PHONE_EXCHANGE_RE.search(_normalize(raw_text[:upgrade.start()]))
            or (
                not _NEGATION_RE.search(previous_user)
                and _PERSONAL_PHONE_EXCHANGE_RE.fullmatch(previous_user.rstrip(".!? "))
            )
        ):
            match = upgrade
    if match:
        model = re.sub(r"\s+", " ", match.group("target_model")).strip()
        target_line_end = raw_text.find("\n", match.end("target_model"))
        if target_line_end < 0:
            target_line_end = len(raw_text)
        details = raw_text[match.end("target_model") : target_line_end].strip()
        if match is valued_trade:
            details = _BARE_TRADE_TARGET_STORAGE_RE.sub(r"\g<capacity> GB", details)
        return " ".join(part for part in (f"iPhone {model}", details) if part)

    stock = _STOCK_BEFORE_TRADE_RE.search(normalized)
    if (
        stock
        and not _NON_APPLE_RE.search(normalized)
        and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(normalized)
    ):
        target = f"iPhone {stock['model']} {stock['size']}"
        return f"{target} ou {stock['other']}" if stock["other"] else target

    match = _TARGET_FIRST_AVAILABLE_TRADE_IN_RE.search(normalized)
    if not match or _NON_APPLE_RE.search(normalized):
        return None
    offered_device_context = normalized[match.end() :]
    if (
        not _COMPLETE_DEVICE_DETAIL_RE.search(offered_device_context)
        or not re.search(
            r"\b(?:diferenc\w*|troca|trocar|entrada|volta|troco)\b",
            offered_device_context,
        )
    ):
        return None

    model = re.sub(r"\s+", " ", match.group("target_model")).strip()
    details = re.sub(r"[\s,;:.-]+$", "", match.group("target_details")).strip()
    return " ".join(part for part in (f"iPhone {model}", details) if part)


def _has_compact_owned_iphone_exchange_offer(text: str) -> bool:
    normalized = _normalize(text)
    return bool(
        _COMPACT_OWNED_IPHONE_VARIANT_RE.search(normalized)
        and _has_explicit_device_exchange_context(normalized)
        and not _NON_APPLE_RE.search(normalized)
        and not _NEGATION_RE.search(normalized)
        and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(normalized)
    )


def _has_implicit_device_upgrade_offer(text: str) -> bool:
    owned_device = _OWNED_NUMBERED_IPHONE_RE.search(text) or (
        _has_complete_owned_device_profile(text)
    )
    # Batched messages may list offered iPhone details between "trocar" and the target.
    detailed_exchange = _DETAILED_IPHONE_EXCHANGE_OFFER_RE.search(text)
    detailed_device_exchange_offer = False
    if detailed_exchange:
        offered_devices = detailed_exchange.group("offered_devices")
        detailed_device_exchange_offer = bool(
            _APPLE_PRODUCT_RE.search(offered_devices)
            and re.search(r"\b\d{2,4}\s*(?:gb|tb)\b", offered_devices)
            and _COMPLETE_DEVICE_DETAIL_RE.search(offered_devices)
        )
    explicit_model_upgrade = (
        _IMPLICIT_UPGRADE_TARGET_RE.search(text)
        and _IMPLICIT_UPGRADE_DETAIL_RE.search(text)
    )
    explicit_device_entry = (
        _IMPLICIT_DEVICE_ENTRY_RE.search(text)
        and _BARE_IPHONE_MODEL_RE.search(text)
        and _IMPLICIT_UPGRADE_DETAIL_RE.search(text)
    )
    # WhatsApp may batch a buyback-price question and the follow-up upgrade
    # request into one text. The device is introduced as "um iPhone 12" rather
    # than "meu iPhone 12", so the ordinary owned-device pattern does not see
    # it; the buyback wording, condition detail, and explicit target together
    # still identify a complete-device evaluation.
    batched_price_upgrade = (
        _PRICE_BUYBACK_RE.search(text)
        and _APPLE_PRODUCT_RE.search(text)
        and _COMPLETE_DEVICE_DETAIL_RE.search(text)
        and _IMPLICIT_EXCHANGE_TARGET_RE.search(text)
    )
    # A customer may offer a described iPhone for an unspecified upgrade,
    # with a defect listed as its condition (for example, a broken camera).
    # The buyback verb and owned model identify the whole phone as the object.
    owned_device_buyback_upgrade = (
        owned_device
        and _BUYBACK_VERB_RE.search(text)
        and re.search(r"\bupgrade\b", text)
        and _IMPLICIT_UPGRADE_DETAIL_RE.search(text)
        and not _SOFTWARE_UPGRADE_CONTEXT_RE.search(text)
    )
    multi_device_trade_price = _MULTI_DEVICE_TRADE_PRICE_RE.search(text)
    explicit_exchange_context = _has_explicit_device_exchange_context(text)
    repair_without_exchange = (
        _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(text)
        and not explicit_exchange_context
    )
    return bool(
        (
            multi_device_trade_price
            or batched_price_upgrade
            or owned_device_buyback_upgrade
            or detailed_device_exchange_offer
            or (
                owned_device
                and (
                    explicit_model_upgrade
                    or _IMPLICIT_OWNED_EXCHANGE_TARGET_RE.search(text)
                    or _IMPLICIT_GENERIC_UPGRADE_RE.search(text)
                    or _IMPLICIT_SIZE_DOWN_EXCHANGE_RE.search(text)
                    or _IMPLICIT_MODEL_EXCHANGE_RE.search(text)
                    or explicit_device_entry
                )
            )
        )
        and not _NON_APPLE_RE.search(text)
        and not repair_without_exchange
    )


_CATALOG_PURCHASE_ADVICE_RE = re.compile(
    r"(?:\b(?:compensa|vale\s+a\s+pena)\b.{0,35}\b"
    r"(?:pega\w*|compr\w*|levar\w*|ficar\s+com)\b"
    r"|\b(?:pega\w*|compr\w*|levar\w*|ficar\s+com)\b.{0,35}\b"
    r"(?:compensa|vale\s+a\s+pena)\b)",
    re.IGNORECASE,
)
_CATALOG_PRODUCT_PRICE_REQUEST_RE = re.compile(
    r"\bquanto\s+(?:custa|ta|esta|fica|ficaria)\s+(?:(?:o|um|uma)\s+)?"
    r"(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b"
    r"|\bqual\s+(?:e\s+)?(?:o\s+)?(?:preco|valor)\s+"
    r"(?:(?:do|da|de)\s+)?(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b"
    r"|\b(?:preco|valor)\s+(?:do|da|de)\s+"
    r"(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b",
    re.IGNORECASE,
)
_CATALOG_PRICE_DEVICE_ENTRY_CUE_RE = re.compile(
    r"\b(?:dando|dou|dar|der|entregando|entregar|passando|passar|usando|usar)\s+"
    r"(?:(?:o|a)\s+)?(?:meu|minha|ele|ela)\b",
    re.IGNORECASE,
)
_CATALOG_PRICE_RECALL_CONTEXT_RE = re.compile(
    r"\b(?:estava|tava)\s+vendo\b.{0,50}\b(?:celular|aparelho|iphone)\b"
    r".{0,50}\b(?:contigo|(?:com|de)\s+(?:voces|vcs)|na\s+loja)\b",
    re.IGNORECASE,
)
_CATALOG_PRICE_RECALL_AMOUNT_RE = re.compile(
    r"\b(?:era|foi|custava|custou|estava\s+por|por)\s+(?:r\$\s*)?"
    r"(?P<amount>(?:\d{1,3}(?:[.,]\d{3})+|\d{3,5})(?:[.,]\d{1,2})?)\b",
    re.IGNORECASE,
)


def _parse_catalog_price_amount(value: str) -> float | None:
    normalized = value.strip()
    if "," in normalized and "." in normalized:
        normalized = normalized.replace(".", "").replace(",", ".")
    elif "," in normalized:
        integer, fraction = normalized.rsplit(",", 1)
        normalized = normalized.replace(",", "") if len(fraction) == 3 else f"{integer}.{fraction}"
    elif "." in normalized:
        integer, fraction = normalized.rsplit(".", 1)
        normalized = normalized.replace(".", "") if len(fraction) == 3 else f"{integer}.{fraction}"
    try:
        amount = float(normalized)
    except ValueError:
        return None
    return amount if amount > 0 else None


def catalog_price_recall_amount(text: str | None) -> float | None:
    """Extract a remembered catalog price from an informal product reference."""
    normalized = _normalize(text)
    if not normalized or not _CATALOG_PRICE_RECALL_CONTEXT_RE.search(normalized):
        return None
    match = _CATALOG_PRICE_RECALL_AMOUNT_RE.search(normalized)
    return _parse_catalog_price_amount(match.group("amount")) if match else None


def is_catalog_price_recall_request(text: str | None) -> bool:
    """Recognize a remembered store product, not an offer of the customer's device."""
    return catalog_price_recall_amount(text) is not None


def is_catalog_purchase_advice_request(text: str | None) -> bool:
    """Recognize a buyer asking whether a catalog phone is worth buying."""
    normalized = _normalize(text)
    if not normalized or not _CATALOG_PURCHASE_ADVICE_RE.search(normalized):
        return False
    return not bool(
        re.search(
            r"\b(?:na\s+troca|para\s+troca|parte\s+do\s+pagamento|"
            r"como\s+entrada|de\s+entrada|pagamento|entrada|vender|venda|"
            r"avaliar|avaliacao|meu|minha|tenho|possuo|estou\s+com)\b",
            normalized,
        )
    )


def _has_device_reference(text: str) -> bool:
    return bool(_DEVICE_RE.search(text))


_TRADE_IN_BRAND_POLICY_RE = re.compile(
    r"\b(?:se\s+)?nao\s+(?:for|e)\s+(?:um\s+)?iphone\b"
    r"[,?]?\s*(?:(?:vcs|voces|a\s+loja)\s+)?"
    r"(?:pegam?|aceitam?|recebem?)\b.{0,40}"
    r"\b(?:(?:parte|metade)\s+d[oe]\s+pagamento|como\s+entrada|na\s+troca)\b"
)


def is_trade_in_brand_policy_question(text: str | None) -> bool:
    return bool(_TRADE_IN_BRAND_POLICY_RE.search(_normalize(text)))


def is_non_apple_trade_in_request(text: str | None) -> bool:
    """Recognize a non-Apple buyback question before the LLM can offer a form."""
    normalized = _normalize(text)
    if not normalized or not _NON_APPLE_RE.search(normalized):
        return False
    if not (_BUYBACK_VERB_RE.search(normalized) or _NON_APPLE_EXCHANGE_RE.search(normalized)):
        return False
    if not _APPLE_PRODUCT_RE.search(normalized):
        return True

    # When both purchase target and offered device are named, use the device
    # after the buyback cue, or an owned non-Apple device before a purchase
    # target, to identify what the customer is offering.
    for verb_match in _TRADE_IN_DEVICE_OFFER_VERB_RE.finditer(normalized):
        device_match = _TRADE_IN_DEVICE_MENTION_RE.search(
            normalized, verb_match.end()
        )
        if device_match and device_match.start() - verb_match.end() <= 45:
            if device_match.lastgroup == "non_apple":
                return True
            owned_non_apple_before_verb = _OWNED_NON_APPLE_DEVICE_RE.search(
                normalized,
                max(0, verb_match.start() - 65),
                verb_match.start(),
            )
            if (
                owned_non_apple_before_verb
                and _PURCHASE_TARGET_DEVICE_RE.search(
                    normalized[verb_match.end() : device_match.end()]
                )
            ):
                return True

    for exchange_match in _NON_APPLE_EXCHANGE_RE.finditer(normalized):
        previous_devices = list(
            _TRADE_IN_DEVICE_MENTION_RE.finditer(
                normalized,
                max(0, exchange_match.start() - 45),
                exchange_match.start(),
            )
        )
        if previous_devices:
            if previous_devices[-1].lastgroup == "non_apple":
                return True
            continue
        next_device = _TRADE_IN_DEVICE_MENTION_RE.search(
            normalized, exchange_match.end()
        )
        if (
            next_device
            and next_device.start() - exchange_match.end() <= 45
            and next_device.lastgroup == "non_apple"
        ):
            return True
    return False


def has_explicit_trade_in_cue(text: str | None) -> bool:
    """Return whether the customer's own text contains a buyback or exchange cue."""
    normalized = _normalize(text)
    return bool(
        normalized
        and (_BUYBACK_VERB_RE.search(normalized) or _NON_APPLE_EXCHANGE_RE.search(normalized))
    )


def is_upgrade_buyback_price_request(text: str | None) -> bool:
    """Recognize an owned-device buyback quote tied to getting another phone."""
    normalized = _normalize(text)
    return bool(
        (
            _BUYBACK_FOR_UPGRADE_RE.search(normalized)
            and _has_personal_device_reference(normalized)
        )
        or _is_owned_iphone_credit_request(normalized)
    )


def _is_owned_iphone_credit_request(text: str) -> bool:
    return bool(
        _OWNED_NUMBERED_IPHONE_RE.search(text)
        and _DEVICE_CREDIT_TOWARD_IPHONE_RE.search(text)
        and not _NEGATION_RE.search(text)
        and not _NON_APPLE_RE.search(text)
    )


def _is_component_repair_request(text: str | None) -> bool:
    normalized = _normalize(text)
    return bool(
        normalized
        and (
            _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
            or _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(normalized)
        )
        and not _COMPONENT_REPLACEMENT_CONDITION_RE.search(normalized)
    )


def _has_personal_device_reference(text: str) -> bool:
    return bool(
        _OWNED_APPLE_DEVICE_REFERENCE_RE.search(text)
        or re.search(
            r"\b(?:meu|minha|meus|minhas|ele|ela|isso|esse|esta)\b.{0,25}"
            r"\b(?:iphone|ipad|macbook|apple\s+watch|airpods?|celular|"
            r"aparelho|smartphone|telefone|usado|seminovo)\b",
            text,
            flags=re.IGNORECASE,
        )
        or re.search(
            r"\b(?:iphone|ipad|macbook|apple\s+watch|airpods?|celular|"
            r"aparelho|smartphone|telefone)\b.{0,25}"
            r"\b(?:meu|minha|meus|minhas|ele|ela)\b",
            text,
            flags=re.IGNORECASE,
        )
        or re.search(
            r"\b(?:tenho|possuo|estou\s+com|to\s+com)\b\s+(?:um|uma)?\s*"
            r"(?:iphone|ipad|macbook|apple\s+watch|airpods?|celular|"
            r"aparelho|smartphone|telefone)\b",
            text,
            flags=re.IGNORECASE,
        )
        or (
            re.search(
                r"\b(?:eu\s+)?comprei\s+(?:(?:um|uma|o|a)\s+)?"
                r"(?:iphone|ipad|macbook|apple\s+watch|airpods?|celular|"
                r"aparelho|smartphone|telefone)\b",
                text,
                flags=re.IGNORECASE,
            )
            and _GENERIC_TRADE_IN_FOLLOWUP_RE.search(text)
        )
        or re.search(
            r"\b(?:tenho|possuo|estou\s+com|to\s+com)\s+"
            r"(?:\d+|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez)\s+"
            r"iphones?\b",
            text,
            flags=re.IGNORECASE,
        )
    )


def _is_catalog_purchase_observation(text: str) -> bool:
    """Keep future catalog interest out of the device buyback classifier."""
    return bool(
        _APPLE_PRODUCT_RE.search(text)
        and _CATALOG_PURCHASE_OBSERVATION_RE.search(text)
        and _CATALOG_FUTURE_STOCK_RE.search(text)
        and not _CATALOG_OWNED_DEVICE_RE.search(text)
    )


def _has_complete_owned_device_profile(text: str) -> bool:
    """Recognize a detailed Apple device profile as an implicit evaluation offer."""
    return bool(
        _has_personal_device_reference(text)
        and _APPLE_PRODUCT_RE.search(text)
        and re.search(r"\b\d{1,4}\s*(?:gb|tb)\b", text, flags=re.IGNORECASE)
        and _COMPLETE_DEVICE_DETAIL_RE.search(text)
        and not _NON_APPLE_RE.search(text)
    )


def _has_recent_complete_owned_bare_iphone_profile(
    history: list[dict[str, str]] | None,
) -> bool:
    """Recognize a recent bare iPhone model with capacity and condition details."""
    for entry in (history or [])[-8:]:
        if entry.get("role") != "user" or not entry.get("content"):
            continue
        normalized = _normalize(entry.get("content", ""))
        owned_model = _OWNED_BARE_IPHONE_VARIANT_RE.search(normalized)
        if (
            not owned_model
            or _NON_APPLE_RE.search(normalized)
            or _NEGATION_RE.search(normalized)
            or _is_component_repair_request(normalized)
        ):
            continue
        details = normalized[owned_model.end() :]
        has_capacity = re.search(r"\b\d{2,4}\s*(?:gb|tb)?\b", details)
        has_condition = _COMPLETE_DEVICE_DETAIL_RE.search(details) or re.search(
            r"\b(?:funcion\w*|perfeit\w*|impecavel)\b", details
        )
        if has_capacity and has_condition:
            return True
    return False


def is_box_inclusion_question(text: str | None) -> bool:
    """Recognize a buyer asking whether a listed device includes its box."""
    normalized = _normalize(text)
    match = _BOX_INCLUSION_PHRASE_RE.search(normalized)
    if (
        not match
        or _OWNED_BOX_DEVICE_RE.search(normalized)
        or _OWNED_BARE_IPHONE_VARIANT_RE.search(normalized)
    ):
        return False
    return bool(
        _BOX_INCLUSION_QUESTION_LEAD_RE.search(normalized)
        or "?" in normalized[match.end() : match.end() + 40]
    )


def _has_detailed_device_entry_offer(text: str) -> bool:
    """Recognize an owned iPhone offered "na volta" after the target is named."""
    return bool(
        _DEVICE_AS_ENTRY_RE.search(text)
        and (_APPLE_PRODUCT_RE.search(text) or _BARE_IPHONE_MODEL_RE.search(text))
        and _COMPLETE_DEVICE_DETAIL_RE.search(text)
        and not _NON_APPLE_RE.search(text)
    )


def _has_owned_iphone_business_offer(text: str) -> bool:
    """Recognize a numbered iPhone offered informally "pra negócio"."""
    owned_device = _OWNED_NUMBERED_IPHONE_RE.search(text)
    if not owned_device:
        return False

    model = _BARE_IPHONE_MODEL_RE.search(text, owned_device.start())
    if not model or model.start() - owned_device.start() > 20:
        return False

    deal_context = re.search(
        r"\b(?:para|pra)\s+(?:o\s+)?negocio\b"
        r"|\b(?:pega|pegam|aceita|aceitam)\s+(?:no|em)\s+negocio\b",
        text[model.end() : model.end() + 140],
    )
    return bool(deal_context and not _NON_APPLE_RE.search(text))


def _has_device_offer(text: str) -> bool:
    """Detect an offer of a device, not a generic payment method."""
    text = _PAYMENT_METHOD_ACCEPTANCE_RE.sub("", text)
    # The amount can follow the product of interest in a grouped turn.
    # Keep "esse iPhone, 2 mil de entrada" from linking the phone to the entry.
    text = re.sub(
        r"(?:\br\$\s*\d[\d.,]*|\b\d[\d.,]*\s*(?:mil|reais|k)"
        r"|\b\d{3,}|\bmil)\s+de\s+entrada\b",
        " ",
        text,
    )
    if _EXPLICIT_OWNED_IPHONE_TRADE_TARGET_RE.search(text):
        return not _NON_APPLE_RE.search(text)
    # A WhatsApp typo such as "eutenho" can join "eu" and "tenho". The
    # explicit iPhone model and "dar de entrada" still identify a device offer.
    if _OWNED_IPHONE_ENTRY_GIVE_OFFER_RE.search(text):
        return not _NON_APPLE_RE.search(text)
    if _has_detailed_device_entry_offer(text):
        return True
    if _has_owned_iphone_business_offer(text):
        return True
    # An owned bare model followed by "para trocar" is an explicit offer,
    # even when the customer names the target model first and lists condition
    # details (such as a cracked back cover) after the offer.
    if (
        _CONTEXTUAL_BARE_MODEL_TRADE_OFFER_RE.search(text)
        and not _NON_APPLE_RE.search(text)
    ):
        return True
    # A short "aceita um 14 de entrada?" identifies a numbered iPhone even
    # when the customer omits the word "iPhone" and has no catalog context.
    if _BARE_MODEL_ENTRY_OFFER_RE.search(text) and not _NON_APPLE_RE.search(text):
        return True

    # "Queria cotar o meu iPhone" is an offer to evaluate the customer's
    # device, even when the model and condition have not been provided yet.
    if (
        re.search(r"\b(?:cotar|cotacao)\b", text, flags=re.IGNORECASE)
        and _has_personal_device_reference(text)
        and _APPLE_PRODUCT_RE.search(text)
        and not _NON_APPLE_RE.search(text)
    ):
        return True

    # An explicit question about the store's interest in buying a device.
    if re.search(
        r"\b(?:voces?|vcs|a\s+loja)\s+(?:tem|teria|teriam|possui|possuem)\s+"
        r"interesse\s+(?:na|pela)\s+compra\s+d(?:e|o|a)\s+"
        r"(?:(?:um|uma|meu|minha)\s+)?"
        r"(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b",
        text,
    ):
        return True

    # "Teria interesse em comprar um iPhone?" can be a customer's answer to
    # "Como podemos ajudar?". Treat the conditional as a buyback only when the
    # customer identifies their own device or names the store as the buyer.
    interest_purchase = re.search(
        r"\b(?P<verb>tem|teria|teriam|possui|possuem)\s+interesse\s+em\s+compr\w*\b",
        text,
        flags=re.IGNORECASE,
    )
    if interest_purchase and _APPLE_PRODUCT_RE.search(text):
        explicit_store_subject = re.search(
            r"\b(?:voces?|a\s+loja|loja)\b.{0,35}"
            r"\b(?:tem|teria|teriam|possui|possuem)\s+interesse\s+em\s+compr\w*\b",
            text,
            flags=re.IGNORECASE,
        )
        conditional_verb = interest_purchase.group("verb").lower() in {
            "teria",
            "teriam",
        }
        if (
            not conditional_verb
            or explicit_store_subject
            or _has_personal_device_reference(text)
        ):
            return True

    if _BARE_MODEL_EXCHANGE_OFFER_RE.search(text) and not _NON_APPLE_RE.search(text):
        return True

    # A short "pega um 15 Pro Max?" buyback question may omit both "iPhone"
    # and an ownership phrase. Keep explicit purchase phrasing in the catalog.
    if (
        _BARE_IPHONE_BUYBACK_QUESTION_RE.search(text)
        and not _PURCHASE_INTENT_RE.search(text)
        and not _NON_APPLE_RE.search(text)
    ):
        return True

    # Some customers imply the exchange by describing their owned iPhone and
    # asking for a newer model. An explicit model target still requires
    # complete-device details, while "trocar por um mais novo" is explicit
    # exchange language even without a target model or device details.
    if _has_implicit_device_upgrade_offer(text):
        return True

    # A discount request can imply a trade-in even when the customer does not
    # use the words "troca" or "entrada".
    if _IMPLICIT_DEVICE_DISCOUNT_RE.search(text) and not _NON_APPLE_RE.search(text):
        return True

    # Customers commonly state ownership before the sale intent: "tenho um
    # iPhone 11 Pro Max para vender". Keep this ahead of the stock guard below
    # so the model number is not routed as a catalog lookup.
    if re.search(
        r"\b(?:tenho|possuo|estou|estou com|to com)\b"
        r".{0,60}\b(?:para|pra)?\s*vend(?:er|endo|a)\b",
        text,
        flags=re.IGNORECASE,
    ) and _has_device_reference(text):
        return True

    if re.search(
        r"\b(?:trade[- ]?in|retoma|retomar|troca de celular|"
        r"parte do pagamento|como entrada|de entrada|para troca|na troca|na jogada|"
        r"(?:para|pra)\s+(?:uma\s+)?possivel\s+troca)\b",
        text,
        flags=re.IGNORECASE,
    ) and (
        _has_personal_device_reference(text)
        or (
            (
                _BARE_IPHONE_MODEL_RE.search(text)
                or _BARE_MODEL_EXCHANGE_RE.search(text)
                or _has_device_reference(text)
            )
            and _COMPLETE_DEVICE_DETAIL_RE.search(text)
            and not _NON_APPLE_RE.search(text)
        )
    ):
        return True

    if re.search(
        r"\b(?:dar|dou|us[ao]|usar|oferecer|entregar|passar|ficar)\b"
        r".{0,35}\b(?:meu|minha|celular|iphone|aparelho|usado|ele|ela)\b"
        r".{0,35}\b(?:entrada|pagamento|troca)\b",
        text,
        flags=re.IGNORECASE,
    ):
        return True

    if re.search(
        r"\b(?:quero|vou|posso|gostaria de|pretendo)\s+"
        # _normalize turns "vendê-lo" into "vende-lo".
        r"(?:trocar|vender|vende-l[oa]s?|avaliar|oferecer|"
        r"dar(?!\s+(?:uma\s+)?olhad(?:a|inha)\b)|usar|repassar)\b",
        text,
        flags=re.IGNORECASE,
    ) and _has_device_reference(text):
        return True

    if re.search(
        r"\b(?:aceita|aceitam|pega|pegam|pegando|pegm|recebe|recebem|avalia|avaliam)\b"
        r".{0,40}\b(?:meu|minha|meus|minhas|celular|iphone|aparelho|"
        r"usad(?:o|a)s?|seminov(?:o|a)s?|ele|ela)\b",
        text,
        flags=re.IGNORECASE,
    ):
        return True

    # A shop's "venda do iPhone" can be a stock query. Require ownership or
    # a clear device-selling verb before treating this wording as an offer.
    sale_or_valuation_cue = re.search(
        r"\b(?:vender|venda|avaliar|avaliacao|quanto vale|"
        r"quanto voces dao|quanto vcs dao)\b.{0,35}\b(?:meu|minha|"
        r"celular|iphone|aparelho|usado|ele|ela)\b"
        r"|\bvendo\s+(?:o|a|um|uma)?\s*(?:meu|minha|meus|minhas|"
        r"celular|iphone|aparelho|usado|ele|ela)\b",
        text,
        flags=re.IGNORECASE,
    )
    explicit_device_sale_verb = re.search(
        r"\b(?:vender|vendo|vendendo)\b.{0,35}\b"
        r"(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular|aparelho)\b",
        text,
        flags=re.IGNORECASE,
    )
    if (
        sale_or_valuation_cue
        and _has_device_reference(text)
        and (
            _has_personal_device_reference(text)
            or explicit_device_sale_verb
        )
    ):
        return True

    # Pronoun-only phrasing from voice messages: "pega ele como pagamento?"
    return bool(
        re.search(
            r"\b(?:pega\w*|aceita\w*|dar|da|usar|uso)\b"
            r".{0,25}\b(?:ele|ela|isso|esse)\b.{0,30}\b"
            r"(?:entrada|pagamento|troca)\b",
            text,
            flags=re.IGNORECASE,
        )
    )


def _has_explicit_apple_device_sale_offer(text: str) -> bool:
    """Keep an explicit offer to sell a device ahead of repair wording."""
    sale_target = re.search(
        r"\b(?:vender|vendo|vendendo|venda)\s+"
        r"(?:(?:o|a|um|uma)\s+)?"
        r"(?:(?:meu|minha|meus|minhas)\s+)?"
        r"(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b",
        text,
        flags=re.IGNORECASE,
    )
    return bool(
        sale_target
        and _has_device_offer(text)
        and not _NON_APPLE_RE.search(text)
    )


def _is_store_buyback_question(text: str) -> bool:
    """Recognize questions about the shop buying an Apple device."""
    if re.search(r"\b(?:compram|compra)\s+da\s+apple\b", text):
        return False
    if (
        _CATALOG_PRODUCT_PRICE_REQUEST_RE.search(text)
        and re.search(r"\b(?:forma[s]?|metodo[s]?|meio[s]?)\s+de\s+pagamento\b", text)
    ):
        return False
    if _PAYMENT_METHOD_RE.search(text) and not _has_device_reference(text):
        return False

    # A payment question can precede a separate catalog or trade-in request
    # in the same WhatsApp batch. Its "aceitam" refers to payment methods.
    text = _PAYMENT_METHOD_ACCEPTANCE_RE.sub("", text)

    # Customers often ask about the trade-in service without naming the shop:
    # "Gostaria de saber se trocam iPhones?" Keep this distinct from repair
    # requests such as changing a phone's screen or case.
    if _STORE_TRADE_IN_SERVICE_QUESTION_RE.search(text):
        return True

    price_buyback = _PRICE_BUYBACK_RE.search(text)
    buyback_for_upgrade = _BUYBACK_FOR_UPGRADE_RE.search(text)
    if (
        (price_buyback or buyback_for_upgrade)
        and _has_device_reference(text)
        and (
            _COMPLETE_DEVICE_DETAIL_RE.search(text)
            or (buyback_for_upgrade and _has_personal_device_reference(text))
        )
    ):
        return True

    # "Vocês fazem compras de iPhones?" asks whether the store buys
    # customers' devices; here "compra(s)" describes the store's service.
    has_store_buyback_device = _has_device_reference(text) or bool(
        re.search(
            r"\b(?:compr\w*|peg\w*|receb\w*|avali\w*)\b.{0,45}\biphones\b",
            text,
            flags=re.IGNORECASE,
        )
    )
    store_buyback_service = re.search(
        r"\b(?:a\s+loja|loja|cwb\.iphones|voce|voces|vcs)\s+"
        r"(?:realiz\w*|faz\w*|efetu\w*)\s+(?:(?:a|uma)\s+)?compras?\s+de\b",
        text,
        flags=re.IGNORECASE,
    )
    if store_buyback_service and has_store_buyback_device:
        return True

    store_subject = _STORE_BUYBACK_SUBJECT_RE.search(text)
    # In "na compra de um iPhone" or "para compra iPhone 17", compra is a
    # noun describing the customer's purchase, not a verb asking whether the
    # store buys a device.
    customer_purchase_phrase = re.compile(
        r"\b(?:(?:na|em|para|pra|pela|por)\s+|(?:um|uma|a)\s+)?"
        r"compra\s+(?:de|do|da|dum|duma)\b"
        r"|\b(?:para|pra)\s+compra\s+(?=(?:um\s+)?iphone\b)",
        flags=re.IGNORECASE,
    )
    customer_buying_at_store = re.search(
        r"\b(?:vou|vamos|quero|preciso|pretendo|gostaria de)\b.{0,25}"
        r"\bloja\b.{0,25}\bcompr\w*\b",
        text,
        flags=re.IGNORECASE,
    )
    buyback_verb = re.compile(
        r"\b(?:compram|compra|pegam|pegm|pegem|peguem|pegaria|pegariam|aceitam|recebem|avaliam)\b.{0,45}\b"
        r"(?:algum(?:a|s|as)?|produto(?:s)?|iphone|ipad|macbook|apple\s+watch|"
        r"airpods?|celular(?:es)?|aparelho(?:s)?|usad(?:o|a)s?|"
        r"seminov(?:o|a)s?)\b",
        flags=re.IGNORECASE,
    )
    purchase_segments = customer_purchase_phrase.split(text)
    verb_first = next(
        (match for segment in purchase_segments if (match := buyback_verb.search(segment))),
        None,
    )
    if (
        len(purchase_segments) > 1
        and not _has_personal_device_reference(text)
        and verb_first is None
    ):
        buyback_context = None
    else:
        if customer_buying_at_store and not _has_personal_device_reference(text):
            store_subject = None
        buyback_context = store_subject or verb_first
    # "Vcs aceitam" alone is also used for catalog payment questions.
    return bool(buyback_context and has_store_buyback_device) or bool(
        re.search(r"\b(?:vocês|voces|vcs|loja)\b.{0,35}\baceitam\s+usado\b", text, re.IGNORECASE)
    )


def _has_complete_owned_device_buyback_offer(text: str) -> bool:
    """Allow a complete-device sale context to take precedence over repair wording."""
    if not _has_complete_owned_device_profile(text):
        return False
    return bool(
        _is_store_buyback_question(text)
        or re.search(r"\b(?:para|pra)\s+vend\w*\b", text, flags=re.IGNORECASE)
    )


def _is_owned_iphone_buyback_price_request(text: str) -> bool:
    price_request = _PRICE_BUYBACK_RE.search(text)
    if price_request is None:
        return False
    offer = text[price_request.end() :].lstrip()
    return bool(
        (
            (offer.startswith("meu ") and _OWNED_BARE_IPHONE_VARIANT_RE.match(offer))
            or re.match(
                r"(?:(?:meu|um|o)\s+)?(?:iphone\s*)?(?:[6-9]|1\d)\s+"
                r"(?:(?:pro(?:\s+max)?|plus|mini|e|se)\s+)?\d+\s*(?:gb|tb)\b",
                offer,
            )
        )
        and not _NON_APPLE_RE.search(text)
        and not _NEGATION_RE.search(text)
        and not _EXPLICIT_PART_ONLY_OFFER_RE.search(text)
    )


def _has_complete_device_buyback_context(text: str) -> bool:
    """Return True when a part term describes a complete device offer."""
    if _is_owned_iphone_buyback_price_request(text):
        return True
    if _has_abbreviated_iphone_buyback_profile(text):
        return True
    # Customers often list iPhone models and battery health without saying
    # "tenho". In that context, battery health describes the whole phone.
    if (
        _BARE_IPHONE_MODEL_RE.search(text)
        and _COMPLETE_DEVICE_DETAIL_RE.search(text)
        and _BUYBACK_VERB_RE.search(text)
        and not _PARTS_BUYBACK_OBJECT_RE.search(text)
        and not _EXPLICIT_PART_ONLY_OFFER_RE.search(text)
        and not _NON_APPLE_RE.search(text)
        and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(text)
    ):
        return True
    if (
        _OWNED_BARE_IPHONE_VARIANT_RE.search(text)
        and _COMPLETE_DEVICE_DETAIL_RE.search(text)
        and _BUYBACK_VERB_RE.search(text)
        and not _PARTS_BUYBACK_OBJECT_RE.search(text)
        and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(text)
        and not _NEGATION_RE.search(text)
        and not _NON_APPLE_RE.search(text)
    ):
        return True
    # Parts detection runs before trade-in routing. Preserve battery details
    # when an owned iPhone and its explicit upgrade target are both present.
    if _has_implicit_device_upgrade_offer(text):
        return True
    if _has_owned_iphone_business_offer(text):
        return True
    if _has_detailed_device_entry_offer(text):
        return True
    if _BARE_MODEL_EXCHANGE_OFFER_RE.search(text) and not _NON_APPLE_RE.search(text):
        return True
    if _BARE_MODEL_EXCHANGE_RE.search(text) and _COMPLETE_DEVICE_DETAIL_RE.search(text):
        return True
    if _has_complete_device_reference(text) and _BUYBACK_VERB_RE.search(text):
        return True

    # A customer may identify the complete device directly after the buyback
    # verb ("vocês pegam iPhone 17") and send its condition in later
    # fragments. In that case, terms such as "bateria" are specifications,
    # not a request to sell a loose battery.
    for verb_match in _BUYBACK_VERB_RE.finditer(text):
        window = text[verb_match.end() : verb_match.end() + 55]
        device_match = _APPLE_PRODUCT_RE.search(window)
        if not device_match:
            continue
        if _PARTS_RE.search(window[: device_match.start()]):
            continue
        if _COMPLETE_DEVICE_DETAIL_RE.search(text[verb_match.end() :]):
            return True

    for verb_match in _BUYBACK_VERB_RE.finditer(text):
        window = text[verb_match.end() : verb_match.end() + 60]
        part_match = _PARTS_RE.search(window)
        if (
            part_match
            and part_match.start() <= 45
            and _DEVICE_RE.search(window[: part_match.start()])
        ):
            return True

    for part_match in _PARTS_RE.finditer(text):
        prefix = text[max(0, part_match.start() - 45) : part_match.start()]
        suffix = text[part_match.end() : part_match.end() + 60]
        verb_match = _BUYBACK_VERB_RE.search(suffix)
        if (
            _DEVICE_RE.search(prefix)
            and verb_match
            and verb_match.start() <= 45
        ):
            return True

    return False


def _has_complete_device_listing(text: str) -> bool:
    """Recognize a customer's list of complete devices offered for resale."""
    has_sale_language = bool(re.search(r"\b(?:vend(?:endo|er|o|a)|revenda)\b", text))
    has_model_capacity = bool(
        re.search(r"\b\d{1,2}\s+\d+(?:[.,]\d+)?\s*(?:gb|tb)\b", text)
    )
    return has_sale_language and has_model_capacity and _has_device_reference(text)


_COMPLETE_DEVICE_REFERENCE_RE = re.compile(
    r"\b(?:"
    r"(?:"
    r"(?:tenho|possuo|estou com|to com)\s+(?:um|uma)?\s*"
    r"|(?:meu|minha|meus|minhas)\s+"
    r")(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular|"
    r"aparelho|smartphone|telefone)\b"
    r"|(?:o|a)\s+(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular|"
    r"aparelho|smartphone|telefone)\s+"
    r"(?:antig(?:o|a)|usad(?:o|a)|seminov(?:o|a))\b"
    r")",
    re.IGNORECASE,
)


def _has_complete_device_reference(text: str) -> bool:
    """Recognize an owned complete device, not a part followed by its model."""
    for match in _COMPLETE_DEVICE_REFERENCE_RE.finditer(text):
        prefix = text[max(0, match.start() - 35) : match.start()]
        if re.search(_PARTS_RE.pattern + r"\s+(?:de|do|da)\s*$", prefix):
            continue
        return True
    return False


def is_parts_buyback_request(text: str | None) -> bool:
    """Recognize a question about the shop buying repair parts."""
    normalized = _normalize(text)
    if not normalized or not _PARTS_RE.search(normalized):
        return False
    if _has_complete_device_buyback_context(normalized) or _has_complete_device_listing(normalized):
        return False
    store_subject = re.search(
        r"\b(?:voces|vcs|loja|a loja|cwb\.iphones)\b.{0,40}"
        + _BUYBACK_VERB_RE.pattern,
        normalized,
    )
    verb_first = re.search(
        _BUYBACK_VERB_RE.pattern + r".{0,45}" + _PARTS_RE.pattern,
        normalized,
    )
    parts_first = re.search(
        _PARTS_RE.pattern + r".{0,45}" + _BUYBACK_VERB_RE.pattern,
        normalized,
    )
    return bool(store_subject or verb_first or parts_first)


def is_trade_in_request(text: str | None) -> bool:
    """Return True only for an Apple-device sale or trade-in request.

    This guard runs before the model. It intentionally distinguishes stock and
    purchase questions from offers of a customer's device, and distinguishes a
    cash/card entry from a device used as the entry.
    """
    normalized = _normalize(text)
    if not normalized or normalized.startswith("[foto:"):
        return False
    if is_catalog_price_recall_request(normalized):
        return False
    if is_catalog_purchase_advice_request(normalized):
        return False
    if is_completed_trade_in_form(text) or trade_in_catalog_target(text):
        return True
    if _has_abbreviated_iphone_buyback_profile(normalized):
        return True
    if is_parts_buyback_request(normalized):
        return False
    if (
        _is_owned_iphone_credit_request(normalized)
        or _is_owned_iphone_buyback_price_request(normalized)
    ):
        return True

    if _DEVICE_COMPONENT_REPAIR_RE.search(normalized) and not (
        _has_implicit_device_upgrade_offer(normalized)
        or _has_complete_owned_device_buyback_offer(normalized)
        or _has_explicit_apple_device_sale_offer(normalized)
        or _has_complete_device_buyback_context(normalized)
        or (
            _has_complete_owned_device_profile(normalized)
            and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(normalized)
        )
    ):
        return False
    if _NEGATION_RE.search(normalized):
        return False
    if re.fullmatch(
        r"(?:(?:voces|vcs|a loja) )?(?:pegam?|aceitam?|recebem?) "
        r"(?:(?:o|um|meu) )?(?:iphone )?(?:[6-9]|1[0-9])"
        r"(?: pro max| pro| plus| mini| air| e)? "
        r"(?:como )?parte (?:de|do) pagamento[.!?]*",
        normalized,
    ):
        return True
    # "Tenho um 16e pra vende" can omit both the brand and the final r.
    # Bind ownership directly to the phone so a case or a stock question
    # mentioning the same model cannot trigger the evaluation form.
    if re.search(
        r"\b(?:tenho|possuo|estou com|to com) (?:(?:um|o|meu) )?"
        r"(?:(?:celular|aparelho|iphone) )?"
        r"(?:(?:[6-9]|1[0-9])(?: ?(?:pro ?max|pro|plus|mini|air|e))?|xr|xs(?: max)?|se|"
        r"celular|aparelho|iphone)(?: (?:de )?\d{1,4} ?(?:gb|tb))? "
        r"(?:pra|para) vender?\b",
        normalized,
    ) and not _NON_APPLE_RE.search(normalized):
        sale = re.sub(r"\b(pra|para) vende\b", r"\1 vender", normalized)
        return not _NEGATION_RE.search(sale)
    if _PERSONAL_PHONE_EXCHANGE_RE.fullmatch(normalized.rstrip(".!? ")):
        return True
    if re.search(r"\b(?:nao quero|so quero|s[oó] quero)\s+comprar\b", normalized):
        return False
    if (
        re.search(r"\bcompr(?:ar|o|ei)\b.{0,20}\bda\s+apple\b", normalized)
        and not _has_explicit_device_exchange_context(normalized)
    ):
        return False
    if _is_catalog_purchase_observation(normalized):
        return False

    # A first-person question such as "teria como eu compra esse iPhone?" is
    # about the customer buying a catalog item. The bare word "compra" also
    # matches the buyback verb above, so keep an explicit store subject or
    # exchange context as the stronger signal.
    if (
        _FIRST_PERSON_PURCHASE_INTENT_RE.search(normalized)
        and not _STORE_BUYBACK_SUBJECT_RE.search(normalized)
        and not _has_explicit_device_exchange_context(normalized)
        and not _has_complete_owned_device_profile(normalized)
        and not _has_complete_device_buyback_context(normalized)
    ):
        return False

    has_offer = _has_device_offer(normalized)
    if has_offer:
        return True

    # Stock and ordinary purchase questions must stay in the catalog flow.
    if _STOCK_QUERY_RE.search(normalized):
        return False
    if re.search(
        r"\b(?:quero|vou|preciso|pretendo|gostaria de)\s+compr\w*\b",
        normalized,
    ):
        return False
    if re.search(r"\b(?:parcela|parcelar|parcelado|cartao|pix|dinheiro)\b", normalized):
        return False

    # A non-Apple brand must not activate the Apple evaluation form.
    if _NON_APPLE_RE.search(normalized) and not _APPLE_PRODUCT_RE.search(normalized):
        return False

    # Customers sometimes omit "iPhone" before a distinctive numbered model
    # variant (for example, "tenho um 16 Plus"). Keep the model suffix inside
    # the ownership match so an age and a separate catalog model cannot combine.
    if (
        _OWNED_BARE_IPHONE_VARIANT_RE.search(normalized)
        and _COMPLETE_DEVICE_DETAIL_RE.search(normalized)
        and not _NON_APPLE_RE.search(normalized)
    ):
        return True

    if _has_complete_owned_device_profile(normalized) and not is_box_inclusion_question(
        normalized
    ):
        return True

    if _is_store_buyback_question(normalized):
        # "da Apple" means buying from Apple, not buying the customer's device.
        return not bool(re.search(r"\bda\s+apple\b", normalized))

    return bool(
        re.search(
            r"\b(?:avaliacao\s+(?:de\s+)?|avaliar\s+)"
            r"(?:(?:um|o|meu)\s+)?(?:celular|iphone|aparelho|produto)\b",
            normalized,
        )
        or _EXPLICIT_TRADE_IN_EVALUATION_REQUEST_RE.search(normalized)
        or re.search(r"\b(?:aceitam|compram|pegam)\s+(?:usado|seminovo)\b", normalized)
        or _GENERIC_TRADE_IN_ENTRY_QUESTION_RE.search(normalized)
    )


def is_downgrade_request(text: str | None) -> bool:
    """Recognize a phone-model downgrade request, excluding software and other brands."""
    normalized = _normalize(text)
    return bool(
        normalized
        and _DOWNGRADE_REQUEST_RE.search(normalized)
        and not _SOFTWARE_UPGRADE_CONTEXT_RE.search(normalized)
        and not _NON_APPLE_RE.search(normalized)
    )


_PURCHASE_INTENT_RE = re.compile(
    r"\b(?:quero|vou|preciso|pretendo|gostaria de|decidi|optei por)\s+"
    r"(?:(?:na|a|para a|pra)\s+loja\s+)?compr\w*\b"
    r"|\bcomprar\s+(?:um|uma|o|a)?\s*(?:aparelho|celular|iphone|ipad|macbook|novo|outro)\b",
    re.IGNORECASE,
)
_FIRST_PERSON_PURCHASE_INTENT_RE = re.compile(
    r"\b(?:nao\s+)?(?:teria|tem)\s+como\s+eu\s+compr\w*\b"
    r"|\b(?:eu\s+)?(?:posso|poderia|consigo|conseguiria)\s+compr\w*\b"
    r"|\beu\s+compr\w*\b",
    re.IGNORECASE,
)
_GENERIC_DEVICE_NEED_RE = re.compile(
    r"\b(?:preciso|necessito|quero|busco|procuro|estou procurando|to procurando)\b"
    r".{0,18}\b(?:cell|celular(?:es)?|aparelho(?:s)?|smartphone(?:s)?|telefone(?:s)?)\b",
    re.IGNORECASE,
)


_PURCHASE_PICKUP_PAYMENT_RE = re.compile(
    r"\b(?:pix|dinheiro|cartao|credito|debito|a vista|avista)\b"
    r".{0,45}\b(?:buscar|retirar|retirada|levar)\b"
    r"|\b(?:buscar|retirar|retirada|levar)\b"
    r".{0,45}\b(?:pix|dinheiro|cartao|credito|debito|a vista|avista)\b",
    re.IGNORECASE,
)
_MONEY_AMOUNT_RE = re.compile(
    r"(?:\br\$\s*\d[\d.,]*|\b\d[\d.,]*\s*(?:mil|k|reais)\b)",
    re.IGNORECASE,
)


def is_contextual_generic_device_purchase_request(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    """Recognize an unspecified device need after the customer said they would buy."""
    normalized = _normalize(text)
    if (
        not normalized
        or not _GENERIC_DEVICE_NEED_RE.search(normalized)
        or is_trade_in_request(normalized)
    ):
        return False

    recent_user_context = " ".join(
        _normalize(entry.get("content", ""))
        for entry in (history or [])[-8:]
        if entry.get("role") == "user" and entry.get("content")
    )
    return bool(
        recent_user_context
        and _PURCHASE_INTENT_RE.search(recent_user_context)
        and not is_trade_in_request(recent_user_context)
    )


def is_purchase_without_trade_in_request(
    text: str | None,
    history: list[dict[str, str]] | None = None,
) -> bool:
    """Recognize a purchase or catalog payment request without a device offer."""
    normalized = _normalize(text)
    if (
        normalized
        and _MONEY_AMOUNT_RE.search(normalized)
        and _PURCHASE_PICKUP_PAYMENT_RE.search(normalized)
        and _has_device_reference(normalized)
    ):
        return not is_trade_in_request(normalized)

    if not normalized or is_trade_in_request(normalized):
        return False
    if (
        _PURCHASE_INTENT_RE.search(normalized)
        or _FIRST_PERSON_PURCHASE_INTENT_RE.search(normalized)
    ):
        return True
    return is_contextual_generic_device_purchase_request(normalized, history)


_FORM_EM_ANDAMENTO_MARKER = "favor preencher lista de avaliacao"
_TRADE_IN_DEVICE_OFFER_QUESTION_RE = re.compile(
    r"\bqual\s+(?:aparelho|produto|modelo)\b.{0,55}\b"
    r"(?:oferec\w*|deix\w*|dar|entrad\w*)\b",
    re.IGNORECASE,
)


_SHORT_CONFIRMATION_REPLIES = frozenset(("sim", "sim por favor", "sim pfv", "pode", "pode sim", "claro", "ok", "okay", "beleza"))


def _is_photo_offer_message(content: str) -> bool:
    normalized = _normalize(content)
    return bool(
        _FORM_EM_ANDAMENTO_MARKER not in normalized
        and re.search(r"\b(?:foto|fotos|imagem|imagens)\b", normalized)
        and re.search(
            r"\b(?:quer|queria|posso|pode|vou|vamos)\b.{0,40}"
            r"\b(?:ver|enviar|envia|envie|mande|mandar|mostrar|mostra)\b",
            normalized,
        )
        and not re.search(
            r"\b(?:parte do pagamento|como entrada|para troca|trade[- ]?in|"
            r"vender|compramos|aceitam meu|pegam meu|dar meu|usar meu)\b",
            normalized,
        )
    )


def is_photo_offer_confirmation(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    normalized = _normalize(text)
    if re.fullmatch(r"si+m+", normalized):
        normalized = "sim"
    if normalized not in _SHORT_CONFIRMATION_REPLIES or not history:
        return False
    if any(
        entry.get("role") == "user"
        and is_trade_in_request(entry.get("content"))
        for entry in history[-8:]
    ):
        return False
    for entry in reversed(history[-8:]):
        if entry.get("role") != "assistant" or not entry.get("content"):
            continue
        return _is_photo_offer_message(entry.get("content", ""))
    return False


_TRADE_IN_VALUE_PROMPT_RE = re.compile(
    r"\b(?:qual\s+(?:o\s+)?valor|quanto|o\s+valor\s+que)\s+"
    r"(?:voce\s+)?pretende\b"
)


def trade_in_em_andamento(historico: list[dict[str, str]] | None) -> bool:
    """Recognize the form or a recent request for the remaining evaluation details."""
    latest_reply = next(
        (
            _normalize(message.get("content"))
            for message in reversed(historico or [])
            if message.get("role") == "assistant"
        ),
        "",
    )
    if (
        re.search(r"\b(?:completar|concluir|finalizar)\s+a\s+avaliacao\b", latest_reply)
        and _TRADE_IN_VALUE_PROMPT_RE.search(latest_reply)
    ):
        return True
    for message in historico or []:
        if message.get("role") != "assistant":
            continue
        content = message.get("content", "")
        if isinstance(content, str) and _FORM_EM_ANDAMENTO_MARKER in _normalize(content):
            return True
    return False


def is_trade_in_requested_value_response(
    text: str, history: list[dict[str, str]] | None
) -> bool:
    """Recognize the customer's asking price after the bot requested it."""
    if not trade_in_em_andamento(history):
        return False

    latest_reply = next(
        (
            _normalize(message.get("content"))
            for message in reversed(history or [])
            if message.get("role") == "assistant"
        ),
        "",
    )
    if not _TRADE_IN_VALUE_PROMPT_RE.search(latest_reply):
        return False

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return bool(
        lines
        and all(
            re.match(r"^(?:n|nao|sem|sim|nenhum\w*)\b", _normalize(line))
            and "?" not in line
            for line in lines[:-1]
        )
        and re.fullmatch(
            r"(?:(?:em\s+media|cerca\s+de|uns|pretendo)\s+)?"
            r"(?:r\$\s*)?(?:\d{1,3}(?:\.\d{3})+|\d{2,5})"
            r"(?:,\d{1,2})?(?:\s+reais)?[.!]?",
            _normalize(lines[-1]),
        )
    )


def is_trade_in_partial_device_profile(
    text: str, history: list[dict[str, str]] | None
) -> bool:
    """Recognize a customer's description of their iPhone during evaluation."""
    normalized = _normalize(text)
    return bool(
        trade_in_em_andamento(history)
        and "?" not in text
        and re.match(r"iphone\s*\d{1,2}\b", normalized)
        and re.search(r"\bcomprei\s+(?:ele\s+)?(?:novo|semi\s*novo|usado)\b", normalized)
        and not is_purchase_without_trade_in_request(text)
        and not trade_in_catalog_target(text)
    )


_PENDING_TRADE_IN_DETAILS_QUESTION_RE = re.compile(
    r"\b(?:sabe|qual|quais|confirma|confirmar|informar|me\s+diga)\b"
    r".{0,80}\b(?:modelo|capacidade|armazenamento)\b",
    # Some assistant replies list the supported model variants directly and
    # ask the customer to confirm which one they mean without saying "modelo".
    # Keep these answers in the pending evaluation flow instead of the catalog.
    re.IGNORECASE,
)
_PENDING_TRADE_IN_MODEL_CONFIRMATION_QUESTION_RE = re.compile(
    r"\b(?:confirma|confirmar)\b.{0,60}\bse\s+(?:e|seria)\s+"
    r"(?:(?:um|uma|o|a)\s+)?(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b",
    re.IGNORECASE,
)
_PENDING_TRADE_IN_PHOTO_DETAILS_QUESTION_RE = re.compile(
    r"\bfotos?\b.{0,100}\b(?:capacidade|armazenamento)\b",
    re.IGNORECASE,
)
_TRADE_IN_MODEL_CLARIFICATION_ANSWER_RE = re.compile(
    r"^(?:e\s+)?(?:(?:o|a|um|uma)\s+)?(?:iphone\s*)?"
    r"(?:\d{1,2}(?:\s*(?:pro(?:\s*max)?|max|plus|mini|air|e|se))?"
    r"|pro(?:\s*max)?|max|plus|mini|air|e|se)"
    r"(?:[\s,.;:!?]+\d{2,4}\s*(?:gb|tb))?[.!?,\s]*$",
    re.IGNORECASE,
)
_TRADE_IN_CAPACITY_ANSWER_RE = re.compile(
    r"^(?:e\s+)?\d{2,4}\s*(?:gb|tb)[.!?,\s]*$",
    re.IGNORECASE,
)
_ACTIVE_COMPONENT_REPAIR_QUESTION_RE = re.compile(
    r"\b(?:quero|queria|gostaria|preciso|precisa|necessito|pode|poderia|"
    r"consegue|quanto|qual\s+valor|onde|como)\b.{0,45}"
    r"\b(?:trocar|troca|trocando|substitu\w*|consert\w*|repar\w*|arrum\w*)\b"
    r".{0,30}\b(?:pelicula|capa|case|tela|bateria|display|vidro|conector|"
    r"camera|carcaca|microfone|alto\s+falante|chip|numero|linha|cor)\b"
    r"|\b(?:trocar|troca|trocando|substitu\w*|consert\w*|repar\w*|arrum\w*)\b"
    r".{0,25}\b(?:pelicula|capa|case|tela|bateria|display|vidro|conector|"
    r"camera|carcaca|microfone|alto\s+falante|chip|numero|linha|cor)\b"
    r".{0,25}\b(?:quanto|valor|preco|custa|custo)\b",
    re.IGNORECASE,
)


def is_pending_trade_in_evaluation_followup(
    text: str | None,
    image_description: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    """Resume an evaluation when the customer answers a model/details prompt."""
    if not history or trade_in_em_andamento(history):
        return False

    latest_assistant_message = next(
        (
            _normalize(entry.get("content", ""))
            for entry in reversed(history[-8:])
            if entry.get("role") == "assistant" and entry.get("content")
        ),
        "",
    )
    has_recent_trade_in_offer = any(
        entry.get("role") == "user"
        and is_trade_in_request(entry.get("content"))
        and _APPLE_PRODUCT_RE.search(_normalize(entry.get("content", "")))
        and not is_non_apple_trade_in_request(entry.get("content"))
        for entry in history[-16:]
    )
    assistant_asked_for_evaluation_details = bool(
        re.search(r"\b(?:avaliacao|avaliar)\b", latest_assistant_message)
        and (
            _PENDING_TRADE_IN_DETAILS_QUESTION_RE.search(latest_assistant_message)
            or _PENDING_TRADE_IN_MODEL_CONFIRMATION_QUESTION_RE.search(
                latest_assistant_message
            )
        )
        and _APPLE_PRODUCT_RE.search(latest_assistant_message)
    )
    assistant_asked_about_photo_capacity = bool(
        has_recent_trade_in_offer
        and _APPLE_PRODUCT_RE.search(latest_assistant_message)
        and _PENDING_TRADE_IN_PHOTO_DETAILS_QUESTION_RE.search(
            latest_assistant_message
        )
    )
    if not (
        assistant_asked_for_evaluation_details
        or assistant_asked_about_photo_capacity
    ):
        return False

    normalized_text = _normalize(text)
    if (
        is_parts_buyback_request(text)
        or is_non_apple_trade_in_request(text)
        or _EXPLICIT_DEVICE_REPAIR_REQUEST_RE.search(normalized_text)
        or _ACTIVE_COMPONENT_REPAIR_QUESTION_RE.search(normalized_text)
    ):
        return False

    if image_description and _DEVICE_RE.search(_normalize(image_description)):
        return True
    return bool(
        _TRADE_IN_MODEL_CLARIFICATION_ANSWER_RE.fullmatch(normalized_text)
        or _TRADE_IN_CAPACITY_ANSWER_RE.fullmatch(normalized_text)
        or _DEVICE_EVALUATION_CONDITION_RE.search(normalized_text)
    )


def is_pending_trade_in_form_send_request(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    """Recognize a short request to send the evaluation form already discussed."""
    normalized = _normalize(text)
    if (
        not normalized
        or not history
        or not _PENDING_TRADE_IN_FORM_SEND_REQUEST_RE.fullmatch(normalized)
        or is_parts_buyback_request(normalized)
        or is_non_apple_trade_in_request(normalized)
        or _is_component_repair_request(normalized)
    ):
        return False

    recent_entries = history[-16:]
    has_pending_form_context = any(
        entry.get("role") == "assistant"
        and _TRADE_IN_FORM_PENDING_CONTEXT_RE.search(
            _normalize(entry.get("content", ""))
        )
        for entry in recent_entries
    )
    has_recent_trade_in_offer = any(
        entry.get("role") == "user"
        and is_trade_in_request(entry.get("content"))
        and not is_non_apple_trade_in_request(entry.get("content"))
        and not is_parts_buyback_request(entry.get("content"))
        for entry in recent_entries
    )
    assistant_confirmed_trade_in_context = any(
        entry.get("role") == "assistant"
        and _APPLE_PRODUCT_RE.search(_normalize(entry.get("content", "")))
        and re.search(
            r"\b(?:parte do pagamento|como entrada|para troca|troca|"
            r"avaliacao|avaliar)\b",
            _normalize(entry.get("content", "")),
        )
        for entry in history[-8:]
    )
    return bool(
        has_pending_form_context
        and (has_recent_trade_in_offer or assistant_confirmed_trade_in_context)
    )


def is_trade_in_negotiation(text: str | None) -> bool:
    """Detect closing/negotiation language after a trade-in form was sent."""
    normalized = _normalize(text)
    if not normalized:
        return False
    closing = re.search(
        r"\b(?:vamos fechar|pode fechar|fechado|fechamos|topo|"
        r"aceito (?:a oferta|esse valor)|negociar|negociacao|proposta)\b",
        normalized,
    )
    money = bool(re.search(r"\br\$\s*\d|\b\d{2,5}\s*(?:reais|conto|mil)\b", normalized))
    context = bool(re.search(r"\b(?:valor|oferta|usado|iphone|celular|aparelho|troca)\b", normalized))
    return bool(closing and (money or context))


_TRADE_IN_FORM_FIELD_RE = re.compile(
    r"\b(?:marcas de uso|riscos na tela|tem algo quebrado/defeituoso|"
    r"possui algo que ja foi trocado|desbloqueado chip|saude da bateria|"
    r"valor que pretende no seu usado|garantia apple)\b",
    re.IGNORECASE,
)
_TRADE_IN_FORM_ANSWER_RE = re.compile(
    r"(?im)^[ \t]*(?:r|gb|cor)[ \t]*:[ \t]*(\S.*)$"
)
_UNLABELED_TRADE_IN_FORM_MODEL_RE = re.compile(
    r"^(?:iphone\s*)?\d{1,2}"
    r"(?:\s*(?:pro\s*max|pro|max|plus|mini|air)|e|se)?"
    r"(?:\s+\d{2,4}\s*(?:gb|tb)?)?$"
)
_UNLABELED_TRADE_IN_INLINE_CAPACITY_RE = re.compile(
    r"\s(?:\d{2,4}\s*(?:gb|tb)|32|64|128|256|512|1024|2048)$"
)
_UNLABELED_TRADE_IN_MODEL_COLOR_RE = re.compile(
    r"\s+(?:(?:na|da|de)\s+)?cor\s*:?\s+[^?]+$"
)
_UNLABELED_TRADE_IN_COMMA_PROFILE_RE = re.compile(
    r"(?P<model>[^,]+),\s*[a-z]+(?:[ -][a-z]+)*\s*,\s*"
    r"(?P<capacity>\d{2,4}\s*(?:gb|tb)?)"
)
_UNLABELED_TRADE_IN_CAPACITY_RE = re.compile(
    r"(?:\d{1,4}\s*(?:gb|tb)|32|64|128|256|512|1024|2048)"
)
_TRADE_IN_BALANCE_QUESTION_RE = re.compile(
    r"(?:quanto|quando)\s+ficaria\b.*\bcom\s+o\s+meu\s+na\s+troca[?.!]*"
)
_TRADE_IN_FORM_VALUE_RE = re.compile(
    r"(?:r\$\s*)?(?:\d{1,3}(?:[.,]\d{3})+|\d{2,5})(?:[.,]\d{1,2})?"
)


def is_completed_trade_in_form(text: str | None) -> bool:
    """Detect a filled evaluation form, rather than the blank form itself."""
    if not text:
        return False
    normalized = _normalize(text)
    field_count = len(_TRADE_IN_FORM_FIELD_RE.findall(normalized))
    answer_count = len(_TRADE_IN_FORM_ANSWER_RE.findall(text))
    if field_count >= 4 and answer_count >= 4:
        return True

    # Some customers paste the answer values as consecutive lines and omit
    # the R:/Gb:/Cor labels. Recognize a complete iPhone profile by its
    # model, storage, condition, yes/no answers, battery health, and value.
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        first = _normalize(line)
        if not re.fullmatch(
            r"iphone\s+\d{1,2}(?:\s*(?:pro\s*max|pro|max|plus|mini|air)|e|se)?",
            first,
        ):
            continue
        answers = lines[index : index + 13]
        if len(answers) < 12:
            continue
        if not re.fullmatch(r"\d{2,4}\s*(?:gb|tb)?", _normalize(answers[1])):
            continue
        condition_answers = _normalize(" ".join(answers[3:6]))
        if not re.search(r"\b(?:semi\s*novo|seminovo|usado|novo)\b", condition_answers):
            continue
        yes_no_count = sum(
            bool(re.match(r"^(?:sim|nao)\b", _normalize(answer)))
            for answer in answers[4:]
        )
        has_battery_health = any(
            re.search(r"\b\d{1,3}\s*%(?!\d)", _normalize(answer))
            for answer in answers[4:]
        )
        has_value = any(
            _TRADE_IN_FORM_VALUE_RE.fullmatch(_normalize(answer))
            for answer in answers[4:]
        )
        if yes_no_count >= 4 and has_battery_health and has_value:
            return True
    return False


def is_unlabeled_trade_in_form_response(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    """Recognize a bare, line-by-line response to the evaluation form."""
    if not text or not trade_in_em_andamento(history):
        return False

    normalized = _normalize(text)
    if (
        _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(normalized)
        or _EXPLICIT_DEVICE_REPAIR_REQUEST_RE.search(normalized)
    ):
        return False

    lines = [_normalize(line) for line in text.splitlines() if line.strip()]
    if lines and _TRADE_IN_BALANCE_QUESTION_RE.fullmatch(lines[-1]):
        lines.pop()
    models = {}
    for index, line in enumerate(lines[:2]):
        comma_profile = _UNLABELED_TRADE_IN_COMMA_PROFILE_RE.fullmatch(line)
        model = (
            f"{comma_profile['model'].strip()} {comma_profile['capacity']}"
            if comma_profile
            else _UNLABELED_TRADE_IN_MODEL_COLOR_RE.sub("", line)
        )
        if _UNLABELED_TRADE_IN_FORM_MODEL_RE.fullmatch(model):
            models[index] = model
    if not models:
        return False

    capacity_lines = {
        index + 1
        for index, model in models.items()
        if not _UNLABELED_TRADE_IN_INLINE_CAPACITY_RE.search(model)
        and index + 1 < len(lines)
        and _UNLABELED_TRADE_IN_CAPACITY_RE.fullmatch(lines[index + 1])
    }
    has_battery_health = any(
        re.search(r"\b\d{1,3}\s*%(?!\d)", line)
        for line in lines
    )
    has_value = any(
        _TRADE_IN_FORM_VALUE_RE.fullmatch(line)
        for index, line in enumerate(lines[1:], 1)
        if index not in capacity_lines
    )
    field_markers = (
        r"\b(?:novo|semi\s*novo|seminovo|usado)\b",
        r"\b(?:caixa|capinha|carregador|acessorios?)\b",
        r"\b(?:marcas?\s+de\s+uso|riscos?\s+na\s+tela|sem\s+marcas?|"
        r"sem\s+riscos?|quebrad\w*|defeitu\w*)\b",
        r"\b(?:trocad\w*|troquei|repar\w*)\b",
        r"\bdesbloquead\w*\b",
        r"\bgarantia\b",
    )
    answered_field_count = sum(
        bool(re.search(pattern, normalized)) for pattern in field_markers
    )
    if not has_battery_health:
        return False
    if answered_field_count < 3:
        # The positional answers can omit the field names entirely.
        yes_no_count = sum(
            bool(re.fullmatch(r"(?:sim|nao)[.!]*", line)) for line in lines
        )
        return (
            answered_field_count >= 2
            and has_value
            and len(lines) >= 8
            and any(
                _UNLABELED_TRADE_IN_INLINE_CAPACITY_RE.search(model)
                for model in models.values()
            )
            and yes_no_count >= 4
            and "?" not in normalized
        )
    if len(lines) >= 8 and has_value:
        return True

    # A detailed device profile can be forwarded even without an asking price.
    return bool(
        any(
            model.startswith("iphone")
            and (
                _UNLABELED_TRADE_IN_INLINE_CAPACITY_RE.search(model)
                or index + 1 in capacity_lines
            )
            for index, model in models.items()
        )
        and not any("?" in line for line in lines)
        and not is_parts_buyback_request(text)
        and not is_purchase_without_trade_in_request(text)
    )


def _iphone_model_generations(text: str) -> set[int]:
    return {
        int(re.search(r"\d{1,2}", match.group()).group())
        for match in _BARE_IPHONE_MODEL_RE.finditer(text)
    }


def _recent_catalog_price_model_generations(
    history: list[dict[str, str]] | None,
) -> set[int]:
    entries = (history or [])[-8:]
    for index in range(len(entries) - 1, -1, -1):
        entry = entries[index]
        if entry.get("role") != "user" or not entry.get("content"):
            continue

        request = _normalize(entry["content"])
        if not re.search(r"\b(?:quanto|preco|valor|custa)\b", request):
            continue
        requested_generations = _iphone_model_generations(request)
        if not requested_generations:
            continue

        replied_generations: set[int] = set()
        for reply in entries[index + 1 :]:
            if reply.get("role") != "assistant" or not reply.get("content"):
                continue
            content = _normalize(reply["content"])
            if not _APPLE_PRODUCT_RE.search(content) or not re.search(
                r"\b(?:catalogo|disponivel|opcoes|seminovo|lacrado|estoque|bateria)\b|\br\$",
                content,
            ):
                continue
            replied_generations.update(_iphone_model_generations(content))
        return requested_generations & replied_generations

    return set()


def _recent_implicit_discount_context(
    history: list[dict[str, str]] | None,
    text: str,
) -> str:
    """Return user messages from the latest detailed-device discount question."""
    user_messages = [
        _normalize(entry.get("content", ""))
        for entry in (history or [])[-8:]
        if entry.get("role") == "user" and entry.get("content")
    ]
    user_messages.append(_normalize(text))
    quote_indices = [
        index
        for index, message in enumerate(user_messages)
        if _IMPLICIT_DEVICE_DISCOUNT_QUOTE_RE.search(message)
    ]
    if not quote_indices:
        return ""
    return " ".join(user_messages[quote_indices[-1] :])


def is_offered_iphone_value_followup(
    text: str | None, history: list[dict[str, str]] | None
) -> bool:
    normalized = _normalize(text)
    return bool(
        history
        and _OFFERED_IPHONE_VALUE_FOLLOWUP_RE.search(normalized)
        and trade_in_em_andamento(history[-8:])
        and not is_parts_buyback_request(normalized)
        and not is_non_apple_trade_in_request(normalized)
    )


def is_trade_in_context_request(
    text: str | None,
    history: list[dict[str, str]] | None,
) -> bool:
    """Recognize abbreviated trade-in follow-ups using the recent conversation."""
    if is_trade_in_request(text):
        return True

    normalized = _normalize(text)
    if not normalized or not history:
        return False

    if is_offered_iphone_value_followup(normalized, history):
        return True

    if _TRADE_IN_FORM_REQUEST_RE.search(normalized):
        if trade_in_em_andamento(history) or any(
            entry.get("role") == "user"
            and is_trade_in_request(entry.get("content"))
            and not is_non_apple_trade_in_request(entry.get("content"))
            and not is_parts_buyback_request(entry.get("content"))
            for entry in history
        ):
            return True

    if _TRADE_IN_FORM_FIELDS_QUESTION_RE.search(normalized):
        has_pending_form_context = any(
            entry.get("role") == "assistant"
            and _TRADE_IN_FORM_PENDING_CONTEXT_RE.search(
                _normalize(entry.get("content", ""))
            )
            for entry in history[-8:]
        )
        has_recent_trade_in_offer = any(
            entry.get("role") == "user"
            and is_trade_in_request(entry.get("content"))
            and not is_non_apple_trade_in_request(entry.get("content"))
            and not is_parts_buyback_request(entry.get("content"))
            for entry in history[-8:]
        )
        assistant_confirmed_trade_in_context = any(
            entry.get("role") == "assistant"
            and _APPLE_PRODUCT_RE.search(_normalize(entry.get("content", "")))
            and re.search(
                r"\b(?:parte do pagamento|como entrada|para troca|avaliacao|avaliar)\b",
                _normalize(entry.get("content", "")),
            )
            for entry in history[-8:]
        )
        if has_pending_form_context and (
            has_recent_trade_in_offer or assistant_confirmed_trade_in_context
        ):
            return True

    if is_photo_offer_confirmation(text, history):
        return False

    if _is_complete_device_clarification_after_parts_reply(normalized, history):
        return True

    # In a catalog conversation, "dar o 11 de entrada" means the numbered
    # iPhone model, while a bare amount such as "dar 11 de entrada" is money.
    # Require the definite article and recent Apple-product context so cash
    # entry calculations keep their existing route.
    if _BARE_MODEL_ENTRY_FOLLOWUP_RE.search(normalized):
        recent_context = " ".join(
            _normalize(entry.get("content", ""))
            for entry in history[-8:]
            if entry.get("content")
        )
        if _APPLE_PRODUCT_RE.search(recent_context):
            return True

    recent_user_context = " ".join(
        _normalize(entry.get("content", ""))
        for entry in history[-8:]
        if entry.get("role") == "user" and entry.get("content")
    )
    recent_assistant_message = next(
        (
            _normalize(entry.get("content", ""))
            for entry in reversed(history[-8:])
            if entry.get("role") == "assistant" and entry.get("content")
        ),
        "",
    )
    if (
        _TRADE_IN_DEVICE_OFFER_QUESTION_RE.search(recent_assistant_message)
        and re.search(r"\b(?:troca|avaliacao|entrada)\b", recent_assistant_message)
        and re.search(r"\b(?:iphone|ipad|macbook|airpods?|apple\s+watch)\b", normalized)
        and not _NEGATION_RE.search(normalized)
        and not _is_component_repair_request(normalized)
        and not is_parts_buyback_request(normalized)
        and not _NON_APPLE_RE.search(normalized)
    ):
        return True

    user_context = f"{recent_user_context} {normalized}".strip()
    # Customers may answer an explicit buyback question by sending the phone's
    # condition in a second message. The device and trade-in intent can both
    # be split across those turns, even when the bot has only sent its greeting.
    followup_after_trade_in_question = bool(
        is_trade_in_request(recent_user_context)
        and _APPLE_PRODUCT_RE.search(recent_user_context)
        and _COMPLETE_DEVICE_DETAIL_RE.search(normalized)
        and not re.search(
            r"\b(?:faz(?:em)?|da)\s+em\s+\d{1,2}\s*(?:x|vezes)\b",
            normalized,
        )
    )
    if (
        followup_after_trade_in_question
        and not _NEGATION_RE.search(user_context)
        and not _is_component_repair_request(user_context)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
        and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(normalized)
        and not is_parts_buyback_request(user_context)
        and not _NON_APPLE_RE.search(user_context)
    ):
        return True

    # A buyback price question and the phone profile can arrive as separate
    # WhatsApp messages. Treat a later purchase-origin answer as part of that
    # offer only when the recent history also identifies a model, capacity,
    # and device condition.
    fragmented_buyback_profile = bool(
        _PRICE_BUYBACK_RE.search(recent_user_context)
        and _BARE_IPHONE_MODEL_RE.search(user_context)
        and re.search(r"\b\d{1,4}\s*(?:gb|tb)\b", user_context)
        and _COMPLETE_DEVICE_DETAIL_RE.search(user_context)
        and re.search(r"\b(?:comprei|adquiri)\b", normalized)
    )
    if (
        fragmented_buyback_profile
        and not _NEGATION_RE.search(user_context)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(user_context)
        and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(user_context)
        and not is_parts_buyback_request(user_context)
        and not _NON_APPLE_RE.search(user_context)
        and not _SOFTWARE_UPGRADE_CONTEXT_RE.search(user_context)
    ):
        return True

    # A customer may describe an owned Apple device first, then ask in a
    # separate message whether the store takes it as part of the payment.
    # Evaluate ownership and the current buyback cue separately so condition
    # wording such as "peças originais" cannot be mistaken for loose parts.
    if (
        _OWNED_APPLE_DEVICE_REFERENCE_RE.search(recent_user_context)
        and _APPLE_PRODUCT_RE.search(recent_user_context)
        and has_explicit_trade_in_cue(normalized)
        and not _NEGATION_RE.search(normalized)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
        and not is_parts_buyback_request(normalized)
        and not _NON_APPLE_RE.search(user_context)
    ):
        return True

    if (
        re.search(r"\b(?:volta|diferenca)\b", normalized)
        and _has_compact_owned_iphone_exchange_offer(recent_user_context)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(user_context)
        and not is_parts_buyback_request(normalized)
        and not _NON_APPLE_RE.search(user_context)
    ):
        return True

    if (
        _CONTEXTUAL_DEVICE_UPGRADE_REQUEST_RE.search(recent_user_context)
        and _CONTEXTUAL_OWNED_BARE_IPHONE_PROFILE_RE.search(normalized)
        and re.search(r"\b\d{1,4}\s*(?:gb|tb)\b", normalized)
        and _COMPLETE_DEVICE_DETAIL_RE.search(normalized)
        and not _SOFTWARE_UPGRADE_CONTEXT_RE.search(user_context)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
        and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(normalized)
        and not is_parts_buyback_request(normalized)
        and not _NEGATION_RE.search(normalized)
        and not _NON_APPLE_RE.search(user_context)
    ):
        return True

    recent_assistant_contexts = [
        _normalize(entry.get("content", ""))
        for entry in history[-8:]
        if entry.get("role") == "assistant" and entry.get("content")
    ]
    has_recent_apple_catalog_context = any(
        _APPLE_PRODUCT_RE.search(assistant_content)
        and re.search(
            r"\b(?:catalogo|disponivel|opcoes|seminovo|lacrado|estoque|bateria)\b|\br\$",
            assistant_content,
        )
        for assistant_content in recent_assistant_contexts
    )
    # After a catalog offer, "Pede quanto de volta?" can refer to the price
    # difference for the customer's own iPhone. The device profile and catalog
    # offer must both be present in recent history before this shorthand starts
    # the evaluation form.
    if (
        has_recent_apple_catalog_context
        and _PRICE_DIFFERENCE_FOLLOWUP_RE.search(normalized)
        and _has_recent_complete_owned_bare_iphone_profile(history)
        and not _NEGATION_RE.search(user_context)
        and not _is_component_repair_request(normalized)
        and not is_parts_buyback_request(normalized)
        and not _NON_APPLE_RE.search(user_context)
        and not _PURCHASE_INTENT_RE.search(normalized)
        and not _STOCK_QUERY_RE.search(normalized)
        and not _EXPLICIT_STOCK_QUERY_RE.search(normalized)
    ):
        return True

    recent_iphone_mentions = _BARE_IPHONE_MODEL_RE.findall(normalized)
    target_appeared_in_recent_catalog = bool(
        len(recent_iphone_mentions) >= 2
        and any(
            recent_iphone_mentions[-1] in assistant_content
            and _APPLE_PRODUCT_RE.search(assistant_content)
            and re.search(
                r"\b(?:disponivel|opcoes|seminovo|estoque)\b|\br\$",
                assistant_content,
            )
            for assistant_content in recent_assistant_contexts
        )
    )
    # A customer who bought an iPhone from the store may describe its specs and
    # ask the price difference for a recently offered model without saying
    # "troca" or "entrada". Treat that as a pending evaluation only when the
    # complete device profile and the specific catalog offer are both present.
    if (
        has_recent_apple_catalog_context
        and target_appeared_in_recent_catalog
        and _has_store_purchased_iphone_profile(normalized)
        and re.search(r"\bdiferenc\w*\b", normalized)
        and not _NEGATION_RE.search(user_context)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
        and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(normalized)
        and not is_parts_buyback_request(normalized)
        and not _NON_APPLE_RE.search(user_context)
        and not _PURCHASE_INTENT_RE.search(normalized)
        and not _STOCK_QUERY_RE.search(normalized)
        and not _EXPLICIT_STOCK_QUERY_RE.search(normalized)
    ):
        return True

    # A customer may ask how much discount their described iPhone is worth,
    # then send condition details in a separate WhatsApp message. A complete
    # model/capacity/condition profile without catalog or explicit stock intent
    # is an implicit evaluation request even when they omit "meu" or "entrada".
    discount_request_context = _recent_implicit_discount_context(history, normalized)
    if (
        not trade_in_em_andamento(history)
        and not has_recent_apple_catalog_context
        and discount_request_context
        and _IMPLICIT_DEVICE_DISCOUNT_QUOTE_RE.search(discount_request_context)
        and _APPLE_PRODUCT_RE.search(discount_request_context)
        and re.search(r"\b\d{1,4}\s*(?:gb|tb)\b", discount_request_context)
        and _DEVICE_EVALUATION_CONDITION_RE.search(discount_request_context)
        and not _NEGATION_RE.search(discount_request_context)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(discount_request_context)
        and not _NON_APPLE_RE.search(discount_request_context)
        and not _PURCHASE_INTENT_RE.search(discount_request_context)
        and not _STOCK_QUERY_RE.search(discount_request_context)
        and not _EXPLICIT_STOCK_QUERY_RE.search(discount_request_context)
    ):
        return True
    has_recent_apple_catalog_budget_prompt = any(
        _APPLE_PRODUCT_RE.search(assistant_content)
        and re.search(
            r"\b(?:catalogo|disponivel|opcoes|seminovo|lacrado|estoque|bateria)\b|\br\$",
            assistant_content,
        )
        and re.search(
            r"\b(?:qual|quais|que)\s+(?:(?:o|a)\s+)?(?:valor|preco|faixa)\b",
            assistant_content,
        )
        for assistant_content in recent_assistant_contexts
    )
    # After a catalog offer, the customer may answer a budget question by
    # offering owned phones instead of stating a cash amount: "Queria dar meus
    # iPhones 12 ... e um 14 Pro ...". Treat that as an evaluation request only
    # when the same recent assistant message contains the catalog offer and
    # asks for a price range.
    if (
        has_recent_apple_catalog_budget_prompt
        and _CONTEXTUAL_OWNED_APPLE_DEVICE_GIVE_OFFER_RE.search(normalized)
        and not _NEGATION_RE.search(user_context)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
        and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(normalized)
        and not is_parts_buyback_request(normalized)
        and not _NON_APPLE_RE.search(user_context)
    ):
        return True

    recent_exchange_question = any(
        has_explicit_trade_in_cue(entry.get("content", ""))
        and not _is_component_repair_request(entry.get("content", ""))
        and re.search(
            r"\b(?:troca|entrada|parte\s+do\s+pagamento|avaliacao|avaliar|usad\w*)\b",
            _normalize(entry.get("content", "")),
        )
        for entry in history[-8:]
        if entry.get("role") == "user" and entry.get("content")
    )
    has_current_owned_iphone_profile = bool(
        _OWNED_NUMBERED_IPHONE_RE.search(normalized)
        and _COMPLETE_DEVICE_DETAIL_RE.search(normalized)
    )
    # The customer can ask about a trade first, then send their owned iPhone's
    # model and condition after the catalog reply. Join those two turns only
    # when a recent catalog answer and a complete current device profile exist.
    if (
        recent_exchange_question
        and has_recent_apple_catalog_context
        and has_current_owned_iphone_profile
        and not _NEGATION_RE.search(user_context)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
        and not _EXPLICIT_COMPONENT_REPAIR_REQUEST_RE.search(normalized)
        and not is_parts_buyback_request(normalized)
        and not _NON_APPLE_RE.search(user_context)
    ):
        return True

    buyback_price_match = _CONTEXTUAL_IPHONE_BUYBACK_PRICE_RE.search(normalized)
    if (
        buyback_price_match
        and has_recent_apple_catalog_context
        and not _NEGATION_RE.search(normalized)
        and not _NON_APPLE_RE.search(normalized)
    ):
        offered_generation = int(buyback_price_match.group("model"))
        if any(
            target_generation > offered_generation
            for target_generation in _recent_catalog_price_model_generations(history)
        ):
            return True

    has_current_bare_model_trade_offer = bool(
        _CONTEXTUAL_BARE_MODEL_TRADE_OFFER_RE.search(normalized)
        or _CONTEXTUAL_BARE_MODEL_PART_VALUE_OFFER_RE.search(normalized)
        # After a catalog reply, an owned bare generation plus capacity,
        # condition, and a buyback verb can identify the complete phone.
        or (
            _OWNED_NUMBERED_IPHONE_RE.search(normalized)
            and re.search(r"\b\d{2,4}\s*g(?:b)?\b", normalized)
            and _COMPLETE_DEVICE_DETAIL_RE.search(normalized)
            and _BUYBACK_VERB_RE.search(normalized)
        )
    )
    continues_recent_bare_model_trade_offer = bool(
        _CONTEXTUAL_BARE_MODEL_TRADE_OFFER_RE.search(recent_user_context)
        and (
            _GENERIC_TRADE_IN_FOLLOWUP_RE.search(normalized)
            or re.search(
                r"\bcomo\s+parte\s+de\s+a?pagamento\b",
                normalized,
            )
        )
    )
    if (
        (has_current_bare_model_trade_offer or continues_recent_bare_model_trade_offer)
        and has_recent_apple_catalog_context
        and not _NEGATION_RE.search(user_context)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(user_context)
        and not _NON_APPLE_RE.search(user_context)
    ):
        return True

    if _has_abbreviated_iphone_buyback_profile(recent_user_context):
        return True
    # Recover when a multi-device exchange was answered as a new-device
    # warranty question.
    latest_assistant_message = next(
        (
            _normalize(entry.get("content", ""))
            for entry in reversed(history[-4:])
            if entry.get("role") == "assistant" and entry.get("content")
        ),
        "",
    )
    if (
        _MULTI_DEVICE_TRADE_PRICE_RE.search(recent_user_context)
        and _OWNED_NUMBERED_IPHONE_RE.search(normalized)
        and re.search(r"\bgarantia\b", normalized)
        and re.search(r"\blacrados?\b", latest_assistant_message)
        and re.search(r"\b1\s+ano\b", latest_assistant_message)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
        and not _NON_APPLE_RE.search(f"{recent_user_context} {normalized}")
    ):
        return True
    # In a catalog exchange, the customer may describe the upgrade as a
    # question plus an owned model, with the newer target only in the reply.
    if (
        _OWNED_NUMBERED_IPHONE_RE.search(normalized)
        and re.search(r"\bupgrade\b", normalized)
        and not _SOFTWARE_UPGRADE_CONTEXT_RE.search(normalized)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
        and not is_parts_buyback_request(normalized)
        and not _NON_APPLE_RE.search(normalized)
        and any(
            _APPLE_PRODUCT_RE.search(assistant_content)
            and re.search(r"\b(?:catalogo|disponivel|opcoes)\b", assistant_content)
            for assistant_content in (
                _normalize(entry.get("content", ""))
                for entry in history[-8:]
                if entry.get("role") == "assistant" and entry.get("content")
            )
        )
    ):
        return True
    if (
        _GENERIC_TRADE_IN_FOLLOWUP_RE.search(normalized)
        and not _NEGATION_RE.search(normalized)
        and not _DEVICE_COMPONENT_REPAIR_RE.search(normalized)
        and not (
            _PAYMENT_METHOD_RE.search(normalized)
            and not re.search(
                r"\btroca(?:r)?\s+(?:por|para|pra|pro|num|no)\b", normalized
            )
            and not _has_device_offer(normalized)
        )
        and is_trade_in_request(recent_user_context)
        and not _NON_APPLE_RE.search(f"{recent_user_context} {normalized}")
    ):
        return True

    size_exchange_context = f"{recent_user_context} {normalized}".strip()
    if (
        _OWNED_NUMBERED_IPHONE_RE.search(size_exchange_context)
        and _IMPLICIT_SIZE_DOWN_EXCHANGE_RE.search(size_exchange_context)
        and not _NEGATION_RE.search(size_exchange_context)
        and not _NON_APPLE_RE.search(size_exchange_context)
    ):
        return True

    recent_assistant_messages = [
        _normalize(entry.get("content", ""))
        for entry in reversed(history[-8:])
        if entry.get("role") == "assistant" and entry.get("content")
    ]
    trade_in_offer_pending = any(
        "favor preencher lista de avaliacao" not in content
        and (
            (
                re.search(r"\b(?:parte do pagamento|como entrada|para troca)\b", content)
                and _DEVICE_RE.search(content)
            )
            or (
                re.search(r"\b(?:avaliacao|avaliar)\b", content)
                and _DEVICE_RE.search(content)
            )
        )
        for content in recent_assistant_messages
    )

    if normalized in {
        "sim",
        "sim por favor",
        "sim pfv",
        "pode",
        "pode sim",
        "claro",
        "ok",
        "okay",
        "beleza",
    }:
        return trade_in_offer_pending

    # A customer may describe their own iPhone first and ask in a second
    # message whether the store takes "ele" and gives "uma volta". Keep the
    # entry intent when that recent context contains an owned Apple device;
    # otherwise a damage/photo word in the follow-up incorrectly routes to
    # technical assistance.
    if _CONTEXTUAL_DEVICE_ENTRY_FOLLOWUP_RE.search(normalized):
        recent_user_context = " ".join(
            _normalize(entry.get("content", ""))
            for entry in history[-8:]
            if entry.get("role") == "user" and entry.get("content")
        )
        if (
            _APPLE_PRODUCT_RE.search(recent_user_context)
            and _has_complete_device_reference(recent_user_context)
            and not _NON_APPLE_RE.search(recent_user_context)
        ):
            return True

    # Some customers omit "iPhone" in a short follow-up such as
    # "Tenho 14, quanto ficaria dai?" after a product price was discussed.
    owns_numbered_device = re.search(
        r"\b(?:tenho|possuo|estou com|to com)\s+(?:um\s+)?"
        r"(?:iphone\s*)?\d{1,2}\b",
        normalized,
    )
    if (
        owns_numbered_device
        and _CATALOG_PRODUCT_PRICE_REQUEST_RE.search(normalized)
        and not _CATALOG_PRICE_DEVICE_ENTRY_CUE_RE.search(normalized)
    ):
        return False
    asks_for_trade_in_value = re.search(
        r"\b(?:quanto|ficaria|diferenca|troco|valor|pagamento|entrada)\b",
        normalized,
    )
    if not owns_numbered_device or not asks_for_trade_in_value:
        return False
    if re.search(r"\b\d{1,2}\s+anos?\b", normalized):
        return False

    recent_context = " ".join(
        _normalize(entry.get("content", ""))
        for entry in history[-8:]
        if entry.get("content")
    )
    return bool(_APPLE_PRODUCT_RE.search(recent_context))


_COMPLETE_DEVICE_CLARIFICATION_RE = re.compile(
    r"\b(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular|aparelho)\b"
    r".{0,35}\b(?:complet[oa]s?|inteir[oa]s?)\b"
    r"|\b(?:complet[oa]s?|inteir[oa]s?)\b.{0,35}"
    r"\b(?:iphone|ipad|macbook|airpods?|apple\s+watch|celular|aparelho)\b",
    re.IGNORECASE,
)
_NOT_PARTS_CLARIFICATION_RE = re.compile(
    r"\bnao\s+(?:e|eh)\s+avuls[oa]s?\b",
    re.IGNORECASE,
)
_NEGATED_COMPLETE_DEVICE_CLARIFICATION_RE = re.compile(
    r"\b(?:nao|nunca|jamais)\b[,;]?\s+(?:e|esta|ta|veio|tem)\b.{0,20}"
    r"\b(?:complet[oa]s?|inteir[oa]s?)\b",
    re.IGNORECASE,
)


def _is_complete_device_clarification_after_parts_reply(
    text: str,
    history: list[dict[str, str]] | None,
) -> bool:
    """Resume evaluation when a customer clarifies a prior offer was not a part."""
    if (
        not history
        or trade_in_em_andamento(history)
        or not (
            _COMPLETE_DEVICE_CLARIFICATION_RE.search(text)
            or _NOT_PARTS_CLARIFICATION_RE.search(text)
        )
        or _NEGATED_COMPLETE_DEVICE_CLARIFICATION_RE.search(text)
    ):
        return False

    latest_assistant_message = next(
        (
            _normalize(entry.get("content", ""))
            for entry in reversed(history[-8:])
            if entry.get("role") == "assistant" and entry.get("content")
        ),
        "",
    )
    if "nao compramos pecas avulsas" not in latest_assistant_message:
        return False

    prior_user_context = " ".join(
        _normalize(entry.get("content", ""))
        for entry in history[-8:]
        if entry.get("role") == "user" and entry.get("content")
    )
    return bool(
        _OWNED_NUMBERED_IPHONE_RE.search(prior_user_context)
        and _COMPLETE_DEVICE_DETAIL_RE.search(prior_user_context)
        and _BUYBACK_VERB_RE.search(prior_user_context)
        and not is_parts_buyback_request(prior_user_context)
        and not _EXPLICIT_PART_ONLY_OFFER_RE.search(prior_user_context)
        and not _NON_APPLE_RE.search(f"{prior_user_context} {text}")
    )


CONDITION_HANDOFF_REPLY = (
    "N\u00e3o consigo confirmar esse detalhe f\u00edsico somente pelas fotos. "
    "Vou encaminhar sua pergunta para um atendente verificar o estado do aparelho."
)
CONDITION_HANDOFF_REASON = "D\u00favida sobre marcas de uso ou estado f\u00edsico do aparelho"
