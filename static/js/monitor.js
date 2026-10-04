/*
 * The flag that marks one of a business analysis's questions to monitor
 * (monitor_flag in templates/_macros.html): beside the question on its
 * section page, and beside each question in the To Monitor list on the
 * analysis's own page.
 *
 * A click turns it over at once and saves it, and turns it back - with a note
 * saying why - if the save does not get through. Every change is announced
 * with a `monitor-change` event, { on }, that bubbles up the page: the To
 * Monitor list keeps its count by it, and dims an entry no longer monitored
 * rather than dropping it, so a flag clicked by mistake can be clicked again.
 */

function monitorFlag({ url, on }) {
  return {
    on,
    saving: false,
    error: '',

    async toggle() {
      if (this.saving) return;
      const wanted = !this.on;
      this.error = '';
      this.set(wanted);
      this.saving = true;
      try {
        const response = await fetch(url, { method: 'POST', body: new URLSearchParams({ monitored: wanted }) });
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          this.fail(typeof body.detail === 'string' ? body.detail : 'Could not save - try again.');
        }
      } catch {
        this.fail('Could not reach the server - try again.');
      } finally {
        this.saving = false;
      }
    },

    fail(message) {
      this.set(!this.on);
      this.error = message;
    },

    set(on) {
      this.on = on;
      this.$dispatch('monitor-change', { on });
    },
  };
}
