// The "Smart meter" sidebar page of UK Smart Meter Statistics.
//
// It asks the integration which cards to show (the websocket command
// "uk_smart_meter_statistics/panel", worked out in panel.py) and draws them
// with Home Assistant's own built-in cards, through the card helpers that
// Home Assistant offers custom cards. Nothing here decides what to show.

const LAYOUT_COMMAND = "uk_smart_meter_statistics/panel";

class UkSmartMeterPanel extends HTMLElement {
  constructor() {
    super();
    this._cards = [];
    this._started = false;
    this._narrow = false;
    this.attachShadow({ mode: "open" }).innerHTML = `
      <style>
        :host {
          display: block;
          min-height: 100%;
          background: var(--primary-background-color);
          color: var(--primary-text-color);
        }
        .toolbar {
          display: flex;
          align-items: center;
          gap: 8px;
          height: var(--header-height, 56px);
          padding: 0 12px;
          background: var(--app-header-background-color, var(--primary-color));
          color: var(--app-header-text-color, var(--text-primary-color));
          font-size: 20px;
        }
        .content { padding: 16px; max-width: 1600px; margin: 0 auto; }
        h2 { margin: 24px 4px 12px; font-weight: 500; }
        h2:first-child { margin-top: 4px; }
        .cards {
          display: grid;
          gap: 16px;
          grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr));
          align-items: start;
        }
        .message { padding: 24px 4px; color: var(--secondary-text-color); }
      </style>
      <div class="toolbar">
        <ha-menu-button></ha-menu-button>
        <span>Smart meter</span>
      </div>
      <div class="content"><div class="message">Loading…</div></div>
    `;
  }

  set hass(hass) {
    this._hass = hass;
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    if (menu) {
      menu.hass = hass;
      menu.narrow = this._narrow;
    }
    for (const card of this._cards) card.hass = hass;
    if (!this._started) {
      this._started = true;
      this._load();
    }
  }

  set narrow(narrow) {
    this._narrow = narrow;
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    if (menu) menu.narrow = narrow;
  }

  set panel(_panel) {}

  async _load() {
    const content = this.shadowRoot.querySelector(".content");
    try {
      const [layout, helpers] = await Promise.all([
        this._hass.callWS({ type: LAYOUT_COMMAND }),
        window.loadCardHelpers(),
      ]);
      content.replaceChildren();
      if (!layout.properties.length) {
        content.append(this._message(
          "No smart meter data to show yet. Check Settings → Devices & services → " +
          "UK Smart Meter Statistics, and Settings → Repairs."
        ));
        return;
      }
      for (const property of layout.properties) {
        const title = document.createElement("h2");
        title.textContent = property.title;
        const grid = document.createElement("div");
        grid.className = "cards";
        for (const config of property.cards) {
          const card = helpers.createCardElement(config);
          card.hass = this._hass;
          this._cards.push(card);
          grid.append(card);
        }
        content.append(title, grid);
      }
    } catch (err) {
      content.replaceChildren(this._message(
        "The Smart meter page could not be loaded: " + (err && err.message ? err.message : err)
      ));
    }
  }

  _message(text) {
    const div = document.createElement("div");
    div.className = "message";
    div.textContent = text;
    return div;
  }
}

if (!customElements.get("uk-smart-meter-panel")) {
  customElements.define("uk-smart-meter-panel", UkSmartMeterPanel);
}
