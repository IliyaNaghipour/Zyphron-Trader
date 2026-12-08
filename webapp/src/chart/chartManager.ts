import {
  CandlestickSeries,
  ColorType,
  LineSeries,
  createChart,
  createSeriesMarkers,
  type CandlestickData,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type LineData,
  type SeriesMarker,
  type Time,
} from "lightweight-charts";
import { ZonePrimitive, type ZoneItem } from "./zonePrimitive";

export class ChartManager {
  private readonly chart: IChartApi;
  private readonly candleSeries: ISeriesApi<"Candlestick">;
  private readonly equitySeries: ISeriesApi<"Line">;
  private readonly markersPlugin: ISeriesMarkersPluginApi<Time>;
  private readonly zonePrimitive: ZonePrimitive;

  constructor(container: HTMLElement) {
    this.chart = createChart(container, {
      layout: {
        attributionLogo: true,
        background: { type: ColorType.Solid, color: "#0d1117" },
        textColor: "#c9d1d9",
      },
      grid: {
        vertLines: { color: "#1c2128" },
        horzLines: { color: "#1c2128" },
      },
      timeScale: {
        timeVisible: true,
        secondsVisible: false,
      },
      autoSize: true,
    });

    // Pane 0 (~72%): Candlesticks + ZonePrimitive + Series Markers
    this.candleSeries = this.chart.addSeries(CandlestickSeries, {
      upColor: "#26a69a",
      downColor: "#ef5350",
      borderVisible: false,
      wickUpColor: "#26a69a",
      wickDownColor: "#ef5350",
    });
    this.zonePrimitive = new ZonePrimitive();
    this.candleSeries.attachPrimitive(this.zonePrimitive);
    this.markersPlugin = createSeriesMarkers(this.candleSeries, []);

    // Pane 1 (~28%): Equity Curve / Drawdown
    const equityPane = this.chart.addPane();
    this.chart.panes()[0]?.setStretchFactor(0.72);
    equityPane.setStretchFactor(0.28);
    this.equitySeries = equityPane.addSeries(LineSeries, {
      color: "#38bdf8",
      lineWidth: 2,
    });
  }

  setInitialBars(bars: CandlestickData<Time>[]): void {
    this.candleSeries.setData(bars.slice(-500));
    this.chart.timeScale().fitContent();
  }

  updateBar(bar: CandlestickData<Time>): void {
    this.candleSeries.update(bar);
  }

  setEquityCurve(points: LineData<Time>[]): void {
    this.equitySeries.setData(points);
  }

  setMarkers(markers: SeriesMarker<Time>[]): void {
    this.markersPlugin.setMarkers(markers);
  }

  setZones(zones: ZoneItem[]): void {
    this.zonePrimitive.setZones(zones);
  }

  destroy(): void {
    this.chart.remove();
  }
}
