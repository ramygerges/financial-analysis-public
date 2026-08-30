/*
 * Click two cells on the same metric row to see how it moved between those
 * fiscal dates.
 *
 * Values are read back off the rendered cells rather than shipped separately.
 * They carry about five significant figures ("159.43B"), so a percentage change
 * derived from them is accurate to roughly 0.003% - far below anything this
 * display shows. The alternative was threading raw numbers out of
 * `calculate_row`, which is a line-by-line port of the investor's own formulas
 * and carries a differential test suite specifically to stop it being reworked.
 *
 * Direction is always OLDER -> NEWER regardless of which cell is clicked first:
 * the columns run newest-leftwards, so click order says nothing about intent.
 */

const SUFFIX_MULTIPLIERS = { T: 1e12, B: 1e9, M: 1e6, K: 1e3 };

/* "159.43B" -> 159430000000, "14.00%" -> 14, "N/A" -> null. */
function parseCellValue(text) {
  const raw = (text || '').trim();
  if (!raw || raw === 'N/A') return null;

  const isPercent = raw.endsWith('%');
  const body = isPercent ? raw.slice(0, -1) : raw;
  const suffix = body.slice(-1).toUpperCase();
  const multiplier = SUFFIX_MULTIPLIERS[suffix] || 1;
  const number = Number((multiplier === 1 ? body : body.slice(0, -1)).replace(/,/g, ''));

  return Number.isFinite(number) ? { value: number * multiplier, isPercent } : null;
}

function formatSigned(value, decimals = 2) {
  const sign = value > 0 ? '+' : '';
  return sign + value.toLocaleString(undefined, { maximumFractionDigits: decimals, minimumFractionDigits: decimals });
}

function formatMagnitude(value) {
  const magnitude = Math.abs(value);
  for (const [suffix, scale] of [['T', 1e12], ['B', 1e9], ['M', 1e6], ['K', 1e3]]) {
    if (magnitude >= scale) return (value / scale).toFixed(2) + suffix;
  }
  return value.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

function metricComparison() {
  return {
    first: null,
    second: null,

    isSelected(metric, date) {
      return [this.first, this.second].some((p) => p && p.metric === metric && p.date === date);
    },

    select(metric, date, text) {
      const parsed = parseCellValue(text);
      if (parsed === null) return; // N/A and blanks aren't comparable

      const point = { metric, date, ...parsed, text: (text || '').trim() };

      // Clicking a selected cell again clears it.
      if (this.first && this.first.metric === metric && this.first.date === date) {
        this.first = this.second;
        this.second = null;
        return;
      }
      if (this.second && this.second.date === date) {
        this.second = null;
        return;
      }
      // A different metric starts over - comparing revenue to ROE is never meant.
      if (!this.first || this.first.metric !== metric) {
        this.first = point;
        this.second = null;
        return;
      }
      this.second = point;
    },

    clear() {
      this.first = null;
      this.second = null;
    },

    get ready() {
      return Boolean(this.first && this.second);
    },

    /* Older first, whichever was clicked first. Dates are ISO, so they sort. */
    get ordered() {
      if (!this.ready) return null;
      return this.first.date <= this.second.date ? [this.first, this.second] : [this.second, this.first];
    },

    get result() {
      if (!this.ready) return null;
      const [from, to] = this.ordered;
      const change = to.value - from.value;

      if (from.value === 0) {
        return { from, to, change, percent: null, note: 'No percentage from a starting value of zero.' };
      }
      // A move across zero makes the ratio meaningless rather than merely
      // large: -9.4B to +6.9B reads as -173%, which inverts what happened.
      if (Math.sign(from.value) !== Math.sign(to.value)) {
        return {
          from,
          to,
          change,
          percent: null,
          note: from.value < 0 ? 'Moved from negative to positive - a percentage would invert the meaning.'
                               : 'Moved from positive to negative - a percentage would invert the meaning.',
        };
      }
      // Magnitude of the base, so a shrinking loss reads as an improvement
      // rather than a fall.
      return { from, to, change, percent: (change / Math.abs(from.value)) * 100, note: null };
    },

    /* Values and absolute change only. The percentage is shown beside this as a
       badge, and repeating it here made the line long enough to wrap the header
       row - which moved the table under the cursor. */
    get summary() {
      const result = this.result;
      if (!result) return '';
      const { from, to, change } = result;
      const delta = from.isPercent ? `${formatSigned(change)} pts` : formatMagnitude(change);
      return `${from.text} → ${to.text} (${delta})`;
    },
  };
}
