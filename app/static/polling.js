/* Run polling with bounded backoff and stale-response protection. */
(function (root) {
  "use strict";
  class RunPoller {
    constructor({refresh, onError = () => {}, onRecovered = () => {},
      setTimer = (fn, delay) => setTimeout(fn, delay),
      clearTimer = timer => clearTimeout(timer), interval = 700, maxDelay = 10000}) {
      Object.assign(this, {refresh, onError, onRecovered, setTimer, clearTimer, interval, maxDelay});
      this.generation = 0;
      this.timer = null;
    }
    stop() {
      this.generation += 1;
      if (this.timer !== null) this.clearTimer(this.timer);
      this.timer = null;
    }
    start(id) {
      this.stop();
      const generation = this.generation;
      const isCurrent = () => generation === this.generation;
      let failures = 0;
      const schedule = delay => {
        this.timer = this.setTimer(() => { this.timer = null; void tick(); }, delay);
      };
      const tick = async () => {
        try {
          const active = await this.refresh(id, isCurrent);
          if (!isCurrent()) return;
          if (failures) this.onRecovered();
          failures = 0;
          if (active) schedule(this.interval);
        } catch (error) {
          if (!isCurrent()) return;
          failures += 1;
          const retrying = !error.status || error.status >= 500 ||
            [408, 429].includes(error.status);
          const delay = Math.min(this.maxDelay, this.interval * 2 ** Math.min(failures, 5));
          this.onError(error, {retrying, delay, failures});
          if (retrying) schedule(delay);
        }
      };
      return tick();
    }
  }
  if (typeof module !== "undefined" && module.exports) module.exports = RunPoller;
  else root.DovodRunPoller = RunPoller;
})(typeof window !== "undefined" ? window : globalThis);
