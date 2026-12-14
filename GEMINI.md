# Diretrizes do Projeto (GEMINI.md)

## Stack Tecnológica
- **Backend:** Python + FastAPI (`src/api_server.py`)
- **Banco de Dados:** SQLite (`database.db`)

## Escopo de Ativos e Idioma
- O escopo atual é **100% focado em**:
  - **Ações EUA** (S&P 500)
  - **ETFs EUA**
  - **Criptomoedas**
- Conteúdo e dados de mercado em **inglês**.
- **Fora de escopo:** Não incluir ativos da B3 nem BDRs.

## Boas Práticas e Arquitetura

### 1. Resiliência em Chamadas de API Externa
- Todas as chamadas a APIs externas devem ser envolvidas em blocos `try/except`.
- Sempre retornar um **fallback seguro** (valores padrão válidos, listas vazias ou objetos estruturados), garantindo que nunca seja retornado `None` para o frontend.

### 2. Isolamento de Simuladores
- Qualquer novo simulador deve ser implementado em um **arquivo próprio e isolado** e exposto em uma **rota isolada** no FastAPI.
