(() => {
  const rentalForm = document.getElementById("rentalSearchForm");
  if (!rentalForm) {
    const homeForm = document.querySelector(".wm-home-search");
    if (homeForm) {
      const pickup = homeForm.elements.pickup_date;
      const dropoff = homeForm.elements.return_date;
      const today = new Date();
      const localDate = new Date(today.getTime() - today.getTimezoneOffset() * 60000);
      pickup.min = localDate.toISOString().slice(0, 10);
      dropoff.min = pickup.min;
      pickup.addEventListener("change", () => {
        dropoff.min = pickup.value || pickup.min;
        if (dropoff.value && dropoff.value < dropoff.min) dropoff.value = "";
      });
    }
    const link = {
      "#ws-rent": "[data-wm-home-rent]",
      "#ws-buy": "[data-wm-home-buy]",
    }[window.location.hash];
    const destination = link && document.querySelector(link);
    if (destination) window.location.replace(destination.href);
    return;
  }

  const query = new URLSearchParams(window.location.search);
  // The existing rental script installs and initializes the booking form at DOM ready.
  window.addEventListener("load", () => {
    const category = query.get("category");
    if (category) {
      const categoryTab = Array.from(document.querySelectorAll(".rental-category"))
        .find((button) => button.dataset.category === category);
      if (categoryTab) categoryTab.click();
    }
    if (query.get("from_market_home") !== "1") return;

    const setters = {
      pickupLocation: query.get("pickup_location")?.slice(0, 120),
      pickupDate: query.get("pickup_date"),
      returnDate: query.get("return_date"),
    };
    for (const [id, value] of Object.entries(setters)) {
      const field = document.getElementById(id);
      if (value && field) field.value = value;
    }
    const sameLocation = document.getElementById("sameLocation");
    if (sameLocation) sameLocation.checked = query.get("same_location") === "1";
    document.getElementById("pickupLocation")?.dispatchEvent(new Event("input", { bubbles: true }));
    for (const id of ["sameLocation", "pickupDate", "returnDate"]) {
      document.getElementById(id)?.dispatchEvent(new Event("change", { bubbles: true }));
    }
    const dropOff = document.getElementById("dropoffLocation");
    if (sameLocation && !sameLocation.checked && dropOff) dropOff.value = "";
  });
})();
