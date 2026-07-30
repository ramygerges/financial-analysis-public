"""
VERBATIM copy of the original app.py's `filter_companies` (commit 725b34b),
with one mechanical change: the mysql.connector cursor call is replaced by
SQLAlchemy's `exec_driver_sql`, which uses the same %s paramstyle, so the
reference can run without mysql-connector installed. The query string and
parameter construction - the part under test - are untouched.

Reference implementation for tests/test_screener.py only. Not imported by the
application. If it disagrees with app/db/repositories/screener.py, the new
implementation is what's wrong.
"""

import logging


def filter_companies(connection, period, pe_ratio_min=None, pe_ratio_max=None, ev_oi_min=None, ev_oi_max=None,
                     stock_exchange_short_name=None, market_cap_min=None, market_cap_max=None,
                     roce_min=None, roce_max=None, net_profit_margin_min=None, net_profit_margin_max=None,
                     exclude_seen=False, fiscal_year_min=None, fiscal_year_max=None,
                     market_cap_less_than_cash=None, market_cap_less_than_net_cash=None,
                     tangible_book_greater_than_price=False,
                     operating_income_greater_than_market_cap=False,
                     market_cap_less_than_working_capital=False,
                     shares_dropping_cagr_5pct=False,
                     sort_by='ticker', sort_order='asc'):
    """
    Filter and sort companies based on financial metrics.

    Args:
        stock_exchange_short_name: Can be a single string or a list of strings for multiple exchanges

    Returns a list of dictionaries with company and financial data.
    """
    try:
        # Get latest fiscal date for each company
        # We'll use a subquery to get the most recent fiscal_date for each company
        base_query = """
        SELECT
            c.id as company_id,
            c.ticker,
            c.name,
            c.industry,
            c.seen,
            c.stock_exchange_short_name,
            i.fiscal_date,
            i.revenue,
            i.operating_income,
            i.net_income,
            i.weighted_average_shs_out_dil,
            bs.total_assets,
            bs.total_current_liabilities,
            fm.pe_ratio,
            fm.market_cap,
            fm.enterprise_value,
            CASE
                WHEN i.operating_income IS NOT NULL
                     AND bs.total_assets IS NOT NULL
                     AND bs.total_current_liabilities IS NOT NULL
                     AND (bs.total_assets - bs.total_current_liabilities) > 0
                THEN (i.operating_income / (bs.total_assets - bs.total_current_liabilities)) * 100
                ELSE NULL
            END as roce,
            CASE
                WHEN fm.enterprise_value IS NOT NULL
                     AND i.operating_income IS NOT NULL
                     AND i.operating_income > 0
                THEN fm.enterprise_value / i.operating_income
                ELSE NULL
            END as ev_oi,
            CASE
                WHEN i.net_income IS NOT NULL
                     AND i.revenue IS NOT NULL
                     AND i.revenue > 0
                THEN (i.net_income / i.revenue) * 100
                ELSE NULL
            END as net_profit_margin,
            CASE
                WHEN i.weighted_average_shs_out_dil IS NOT NULL
                     AND i.weighted_average_shs_out_dil > 0
                     AND i5.weighted_average_shs_out_dil IS NOT NULL
                     AND i5.weighted_average_shs_out_dil > 0
                     AND DATEDIFF(i.fiscal_date, i5.fiscal_date) >= 365 * 4.5
                     AND DATEDIFF(i.fiscal_date, i5.fiscal_date) <= 365 * 5.5
                THEN (POW(i.weighted_average_shs_out_dil / i5.weighted_average_shs_out_dil,
                          1.0 / (DATEDIFF(i.fiscal_date, i5.fiscal_date) / 365.0)) - 1.0) * 100
                ELSE NULL
            END as shares_buyback_cagr_5y
        FROM companies c
        INNER JOIN income_statements i ON i.company_id = c.id
        INNER JOIN balance_sheets bs ON bs.company_id = c.id
            AND bs.fiscal_date = i.fiscal_date
            AND bs.period = i.period
        INNER JOIN financial_metrics fm ON fm.company_id = c.id
            AND fm.fiscal_date = i.fiscal_date
            AND fm.period = i.period
        INNER JOIN (
            SELECT company_id, MAX(fiscal_date) as max_fiscal_date
            FROM income_statements
            WHERE period = %s
            GROUP BY company_id
        ) latest ON latest.company_id = c.id AND latest.max_fiscal_date = i.fiscal_date
        LEFT JOIN (
            SELECT i2.company_id, i2.fiscal_date, i2.weighted_average_shs_out_dil,
                   ROW_NUMBER() OVER (
                       PARTITION BY i2.company_id
                       ORDER BY ABS(DATEDIFF(i2.fiscal_date, DATE_SUB(max_dates.max_fiscal_date, INTERVAL 5 YEAR)))
                   ) as rn
            FROM income_statements i2
            INNER JOIN (
                SELECT company_id, MAX(fiscal_date) as max_fiscal_date
                FROM income_statements
                WHERE period = %s
                GROUP BY company_id
            ) max_dates ON max_dates.company_id = i2.company_id
            WHERE i2.period = %s
              AND i2.weighted_average_shs_out_dil IS NOT NULL
              AND DATEDIFF(max_dates.max_fiscal_date, i2.fiscal_date) >= 365 * 4.5
              AND DATEDIFF(max_dates.max_fiscal_date, i2.fiscal_date) <= 365 * 5.5
        ) i5 ON i5.company_id = c.id AND i5.rn = 1
        WHERE i.period = %s
        """

        # Initialize params with period for subquery and main WHERE clause
        # Base query needs 4 periods: latest subquery, i5 max_dates subquery, i5 main WHERE, main WHERE
        params = [period, period, period, period]

        # Build additional WHERE conditions
        where_conditions = []

        # Add filter conditions
        if pe_ratio_min is not None:
            where_conditions.append("fm.pe_ratio >= %s")
            params.append(float(pe_ratio_min))

        if pe_ratio_max is not None:
            where_conditions.append("fm.pe_ratio <= %s")
            params.append(float(pe_ratio_max))

        if ev_oi_min is not None:
            where_conditions.append("(fm.enterprise_value / NULLIF(i.operating_income, 0)) >= %s")
            params.append(float(ev_oi_min))

        if ev_oi_max is not None:
            where_conditions.append("(fm.enterprise_value / NULLIF(i.operating_income, 0)) <= %s")
            params.append(float(ev_oi_max))

        if stock_exchange_short_name:
            # Handle both single string and list of exchanges
            if isinstance(stock_exchange_short_name, str):
                exchanges = [stock_exchange_short_name]
            else:
                exchanges = stock_exchange_short_name

            if exchanges:
                # Create placeholders for IN clause
                placeholders = ','.join(['%s'] * len(exchanges))
                where_conditions.append(f"c.stock_exchange_short_name IN ({placeholders})")
                params.extend(exchanges)

        if market_cap_min is not None:
            where_conditions.append("fm.market_cap >= %s")
            params.append(int(market_cap_min))

        if market_cap_max is not None:
            where_conditions.append("fm.market_cap <= %s")
            params.append(int(market_cap_max))

        if roce_min is not None:
            where_conditions.append("((i.operating_income / NULLIF((bs.total_assets - bs.total_current_liabilities), 0)) * 100) >= %s")
            params.append(float(roce_min))

        if roce_max is not None:
            where_conditions.append("((i.operating_income / NULLIF((bs.total_assets - bs.total_current_liabilities), 0)) * 100) <= %s")
            params.append(float(roce_max))

        if net_profit_margin_min is not None:
            where_conditions.append("((i.net_income / NULLIF(i.revenue, 0)) * 100) >= %s")
            params.append(float(net_profit_margin_min))

        if net_profit_margin_max is not None:
            where_conditions.append("((i.net_income / NULLIF(i.revenue, 0)) * 100) <= %s")
            params.append(float(net_profit_margin_max))

        # Add exclude_seen filter
        if exclude_seen:
            where_conditions.append("(c.seen IS NULL OR c.seen = 0 OR c.seen = FALSE)")

        # Add fiscal year filters
        if fiscal_year_min is not None:
            where_conditions.append("YEAR(i.fiscal_date) >= %s")
            params.append(int(fiscal_year_min))
        if fiscal_year_max is not None:
            where_conditions.append("YEAR(i.fiscal_date) <= %s")
            params.append(int(fiscal_year_max))

        # Add market cap vs cash filters
        if market_cap_less_than_cash == 'true':
            where_conditions.append("fm.market_cap < bs.cash_and_short_term_investments")
            where_conditions.append("bs.cash_and_short_term_investments IS NOT NULL")
        elif market_cap_less_than_cash == 'false':
            where_conditions.append("(fm.market_cap >= bs.cash_and_short_term_investments OR bs.cash_and_short_term_investments IS NULL)")

        if market_cap_less_than_net_cash == 'true':
            where_conditions.append("fm.market_cap < (bs.cash_and_short_term_investments - COALESCE(bs.long_term_debt, 0))")
            where_conditions.append("bs.cash_and_short_term_investments IS NOT NULL")
        elif market_cap_less_than_net_cash == 'false':
            where_conditions.append("(fm.market_cap >= (bs.cash_and_short_term_investments - COALESCE(bs.long_term_debt, 0)) OR bs.cash_and_short_term_investments IS NULL)")

        # Add tangible book per share > price per share filter
        if tangible_book_greater_than_price:
            where_conditions.append("fm.tangible_book_value_per_share > (fm.market_cap / NULLIF(i.weighted_average_shs_out_dil, 0))")
            where_conditions.append("fm.tangible_book_value_per_share IS NOT NULL")
            where_conditions.append("fm.market_cap IS NOT NULL")
            where_conditions.append("i.weighted_average_shs_out_dil IS NOT NULL")
            where_conditions.append("i.weighted_average_shs_out_dil > 0")

        # Add operating income > market cap filter
        if operating_income_greater_than_market_cap:
            where_conditions.append("i.operating_income > fm.market_cap")
            where_conditions.append("i.operating_income IS NOT NULL")
            where_conditions.append("fm.market_cap IS NOT NULL")

        # Add market cap < working capital filter
        if market_cap_less_than_working_capital:
            where_conditions.append("fm.market_cap < (bs.total_current_assets - bs.total_current_liabilities)")
            where_conditions.append("fm.market_cap IS NOT NULL")
            where_conditions.append("bs.total_current_assets IS NOT NULL")
            where_conditions.append("bs.total_current_liabilities IS NOT NULL")
            where_conditions.append("(bs.total_current_assets - bs.total_current_liabilities) > 0")

        # Add shares dropping at 5% CAGR filter
        if shares_dropping_cagr_5pct:
            # Filter for companies where shares CAGR <= -0.05 (dropping at 5% or more)
            # This checks if there exists an income statement from 4.5-5.5 years ago
            # where the CAGR calculation shows a drop of 5% or more
            where_conditions.append("""
                EXISTS (
                    SELECT 1
                    FROM income_statements i3
                    WHERE i3.company_id = c.id
                      AND i3.period = %s
                      AND i3.weighted_average_shs_out_dil IS NOT NULL
                      AND i3.weighted_average_shs_out_dil > 0
                      AND i.weighted_average_shs_out_dil IS NOT NULL
                      AND i.weighted_average_shs_out_dil > 0
                      AND DATEDIFF(i.fiscal_date, i3.fiscal_date) >= 365 * 4.5
                      AND DATEDIFF(i.fiscal_date, i3.fiscal_date) <= 365 * 5.5
                      AND POW(i.weighted_average_shs_out_dil / i3.weighted_average_shs_out_dil,
                              1.0 / (DATEDIFF(i.fiscal_date, i3.fiscal_date) / 365.0)) - 1.0 <= -0.05
                )
            """)
            params.append(period)

        # Add WHERE conditions to query
        if where_conditions:
            where_clause = " AND " + " AND ".join(where_conditions)
            query = base_query + where_clause
        else:
            query = base_query

        # Add sorting
        sort_column_map = {
            'ticker': 'c.ticker',
            'pe_ratio': 'fm.pe_ratio',
            'ev_oi': 'ev_oi',
            'market_cap': 'fm.market_cap',
            'roce': 'roce',
            'net_profit_margin': 'net_profit_margin',
            'shares_buyback_cagr_5y': 'shares_buyback_cagr_5y',
            'revenue': 'i.revenue',
            'operating_income': 'i.operating_income'
        }

        sort_column = sort_column_map.get(sort_by, 'c.ticker')
        order_direction = 'ASC' if sort_order == 'asc' else 'DESC'

        # Handle NULL values in sorting - put them last (MySQL doesn't support NULLS LAST, so we use ISNULL)
        if sort_by in ['pe_ratio', 'ev_oi', 'roce', 'net_profit_margin', 'shares_buyback_cagr_5y']:
            query += f" ORDER BY ISNULL({sort_column}), {sort_column} {order_direction}"
        else:
            query += f" ORDER BY {sort_column} {order_direction}"

        return [dict(r) for r in connection.exec_driver_sql(query, tuple(params)).mappings()]

    except Exception as e:
        logging.error(f"Error filtering companies: {e}")
        return []
