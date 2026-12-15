// The chart slide: a bar per condition (mean, 95% interval), then on the slide's one click the samples behind each mean.
// Every number comes from data/bars.json. The click is an empty fragment (.step) in the section; this module shows its
// state whenever reveal.js changes it, in either direction.
(function () {
  const slide = document.getElementById("bars-slide");
  if (!slide) return;
  const box = slide.querySelector("#bars");
  const step = slide.querySelector(".step");

  fetch("data/bars.json").then((r) => r.json()).then((data) => {
    const W = 1100, H = 640, m = { top: 20, right: 20, bottom: 70, left: 110 };
    const svg = d3.select(box).append("svg").attr("width", W).attr("height", H);
    const g = svg.append("g").attr("transform", `translate(${m.left},${m.top})`);
    const w = W - m.left - m.right, h = H - m.top - m.bottom;

    const x = d3.scaleBand().domain(data.rows.map((d) => d.condition)).range([0, w]).padding(0.45);
    const top = d3.max(data.rows, (d) => Math.max(d.hi, d3.max(d.values)));
    const y = d3.scaleLinear().domain([0, top]).nice().range([h, 0]);

    g.append("g").attr("class", "axis").attr("transform", `translate(0,${h})`).call(d3.axisBottom(x).tickSize(0).tickPadding(14));
    g.append("g").attr("class", "axis").call(d3.axisLeft(y).ticks(5).tickPadding(10));
    g.append("text").attr("class", "axis-label").attr("transform", `translate(${-80},${h / 2}) rotate(-90)`)
      .attr("text-anchor", "middle").text(`value (${data.unit})`);

    const cx = (d) => x(d.condition) + x.bandwidth() / 2;
    g.selectAll(".bar").data(data.rows).join("rect").attr("class", "bar")
      .attr("x", (d) => x(d.condition)).attr("width", x.bandwidth()).attr("y", (d) => y(d.mean)).attr("height", (d) => h - y(d.mean));
    g.selectAll(".interval").data(data.rows).join("line").attr("class", "interval")
      .attr("x1", cx).attr("x2", cx).attr("y1", (d) => y(d.lo)).attr("y2", (d) => y(d.hi));

    const samples = g.append("g").attr("opacity", 0);
    data.rows.forEach((row) => {
      const jitter = d3.scaleLinear().domain([0, row.values.length - 1]).range([-x.bandwidth() * 0.3, x.bandwidth() * 0.3]);
      samples.selectAll(null).data(row.values).join("circle").attr("class", "sample").attr("r", 7)
        .attr("cx", (v, i) => cx(row) + jitter(i)).attr("cy", (v) => y(v));
    });

    const sync = () => samples.transition().duration(Motion.ms(300)).attr("opacity", step.classList.contains("visible") ? 1 : 0);
    ["fragmentshown", "fragmenthidden", "slidechanged", "ready"].forEach((e) => Reveal.on(e, sync));
    sync();
  });
})();
