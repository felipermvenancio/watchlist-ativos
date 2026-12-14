"""Motor de Execução 2: Cálculo Sob Demanda (`src/custom_calc.py`).

Recebe parâmetros via terminal (`ticker`, `valor` simulado e `horizonte` em dias),
executa o papel Quant sob demanda (junto a uma leitura de segurança do Gestor de Risco)
e salva o resultado em `data/last_calc.json`.

Exemplos de uso:
  python src/custom_calc.py AAPL 5000 180
  python src/custom_calc.py --ticker NVDA --valor 10000 --horizonte 365 --classe "US Stock"

One Never:
- Apenas simulação estatística educacional baseada em volatilidade histórica.
- Nunca envia ordens, conecta corretoras ou promete/garante retornos.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.macro_analyst import build_asset_research_links
from src.quant_strategist import QuantStrategist
from src.risk_manager import RiskManager
from src.simulator import resolve_horizon_for_days, simulate_contribution

DISCLAIMER_TEXT = (
    "AVISO IMPORTANTE: Simulação estritamente educacional baseada em histórico de preços e "
    "volatilidade. Rentabilidade passada não garante retorno futuro. Não constitui recomendação "
    "financeira oficial nem executa operações em corretoras."
)


def run_custom_calc(
    ticker: str,
    simulated_amount: float,
    horizon_days: int,
    asset_class: str = "US Stock",
    output_path: Path | None = None,
) -> dict[str, Any]:
    if simulated_amount <= 0:
        raise ValueError("O valor simulado deve ser maior que zero.")
    if horizon_days <= 0:
        raise ValueError("O horizonte (em dias) deve ser maior que zero.")

    out_file = output_path or (PROJECT_ROOT / "data" / "last_calc.json")

    quant_strategist = QuantStrategist(history_period="1y")
    risk_manager = RiskManager()

    print(
        f"Executando Estrategista Quant para {ticker.upper()} | "
        f"Valor simulado: US$ {simulated_amount:,.2f} | Horizonte: {horizon_days} dias..."
    )
    calc_result = quant_strategist.simulate_horizon(
        ticker=ticker,
        simulated_amount=simulated_amount,
        horizon_days=horizon_days,
        asset_class=asset_class,
    )

    # Se existir latest_radar.json, aproveita contexto macro recente sem precisar refazer downloads
    macro_context = None
    radar_file = PROJECT_ROOT / "data" / "latest_radar.json"
    if radar_file.exists():
        try:
            with radar_file.open("r", encoding="utf-8") as fh:
                macro_context = json.load(fh).get("macro")
        except Exception:
            macro_context = None

    risk_eval = risk_manager.evaluate_asset(
        asset_meta={
            "ticker": calc_result["parameters"]["ticker"],
            "name": calc_result["quant"].get("name"),
            "asset_class": asset_class,
        },
        quant_data=calc_result["quant"],
        macro_report=macro_context,
    )

    q_data = calc_result["quant"]
    h_key, h_label = resolve_horizon_for_days(horizon_days)
    matched_score = float(risk_eval.get("scores_summary", {}).get(h_key, 50))
    alpha_simulation = simulate_contribution(
        ticker=calc_result["parameters"]["ticker"],
        initial_amount=simulated_amount,
        horizon_days=horizon_days,
        conviction_score=matched_score,
        volatility_annualized_pct=q_data.get("indicators", {}).get("volatility_annualized_pct"),
        return_12m_pct=q_data.get("price", {}).get("return_12m_pct"),
        max_drawdown_12m_pct=q_data.get("indicators", {}).get("max_drawdown_12m_pct"),
        last_price=q_data.get("price", {}).get("last"),
        horizon_key=h_key,
        horizon_label=h_label,
        currency=q_data.get("currency") or "USD",
    )

    payload = {
        "schema_version": "3.0",
        "disclaimer": DISCLAIMER_TEXT,
        **calc_result,
        "simulation": alpha_simulation,
        "macro_research_links": build_asset_research_links(
            calc_result["parameters"]["ticker"],
            calc_result["quant"].get("name"),
        ),
        "risk": risk_eval,
    }

    out_file.parent.mkdir(parents=True, exist_ok=True)
    with out_file.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)

    last_price = payload["quant"].get("price", {}).get("last")
    fair_price = payload["quant"].get("fair_price", {}).get("estimated_fair_price")
    vol = payload["quant"].get("indicators", {}).get("volatility_annualized_pct")
    rsi = payload["quant"].get("indicators", {}).get("rsi_14")
    inst = payload["quant"].get("institutional", {})
    scores = risk_eval.get("scores_summary", {})
    print(
        f"\nCálculo salvo em: {out_file}\n"
        f"Ticker: {payload['parameters']['ticker']} | Preço: {last_price} | Preço Justo Hist.: {fair_price} | "
        f"Alvo Institucional (12m): {inst.get('target_mean_price')} (Upside: {inst.get('institutional_upside_pct')}%, Consenso: {inst.get('recommendation_key')})\n"
        f"Volatilidade anual: {vol}% | RSI(14): {rsi}\n"
        f"Notas -> Curto: {scores.get('curto_prazo')}/100 | "
        f"Médio: {scores.get('medio_prazo')}/100 | Longo: {scores.get('longo_prazo')}/100 | "
        f"Venda (Take Profit): {scores.get('take_profit')}/100"
    )
    return payload


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Executa o papel Estrategista Quant sob demanda e salva em data/last_calc.json."
    )
    parser.add_argument("pos_ticker", nargs="?", help="Ticker do ativo (ex: AAPL, NVDA, SPY, BTC-USD)")
    parser.add_argument("pos_valor", nargs="?", type=float, help="Valor simulado (ex: 5000)")
    parser.add_argument("pos_horizonte", nargs="?", type=int, help="Horizonte em dias (ex: 180)")

    parser.add_argument("--ticker", "-t", dest="ticker", help="Ticker do ativo (ex: AAPL)")
    parser.add_argument("--valor", "--amount", "-v", dest="valor", type=float, help="Valor simulado")
    parser.add_argument("--horizonte", "--horizon", "-d", dest="horizonte", type=int, help="Horizonte em dias")
    parser.add_argument(
        "--classe",
        "--asset-class",
        dest="asset_class",
        default="US Stock",
        help="Classe do ativo (US Stock, US ETF, Crypto).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "data" / "last_calc.json",
        help="Caminho de saída do JSON.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    ticker = args.ticker or args.pos_ticker
    valor = args.valor if args.valor is not None else args.pos_valor
    horizonte = args.horizonte if args.horizonte is not None else args.pos_horizonte

    if not ticker:
        ticker = input("Informe o ticker (ex: AAPL): ").strip()
    if valor is None:
        valor = float(input("Informe o valor simulado (ex: 5000): ").strip().replace(",", "."))
    if horizonte is None:
        horizonte = int(input("Informe o horizonte em dias (ex: 180): ").strip())

    run_custom_calc(
        ticker=ticker,
        simulated_amount=valor,
        horizon_days=horizonte,
        asset_class=args.asset_class,
        output_path=args.output,
    )
