// @vitest-environment jsdom
import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { PlanetaryMeshSvgCanvas } from './PlanetaryMeshSvgCanvas';
import { EcosystemServiceSvgCanvas } from './EcosystemServiceSvgCanvas';
import { flowPulseTiming, prefersReducedFlowMotion } from './TopologyFlowPulse';
import { buildPlanetaryLayout, SUPREMEAI_MESH_NODES, type MeshNode } from '../meshGraphLayout';
import { ECOSYSTEM_EDGES, ECOSYSTEM_NODES, type NodeHealth } from './topologyCatalog';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function placedFromOverrides(overrides: Record<string, Partial<MeshNode>> = {}) {
  const nodes = SUPREMEAI_MESH_NODES.map((n) => ({
    ...n,
    status: 'healthy' as const,
    latencyMs: 40,
    ...(overrides[n.id] || {}),
  }));
  return buildPlanetaryLayout(nodes);
}

type PlanetaryProps = React.ComponentProps<typeof PlanetaryMeshSvgCanvas>;

function planetaryProps(overrides: Record<string, Partial<MeshNode>> = {}): PlanetaryProps {
  const placed = placedFromOverrides(overrides);
  return {
    placedMeshMap: placed,
    placedMeshNodes: Array.from(placed.values()),
    zoomScale: 1,
    panOffset: { x: 0, y: 0 },
    nodeOffsets: {},
    onChangePanOffset: vi.fn(),
    onChangeNodeOffset: vi.fn(),
    onWheelZoom: vi.fn(),
    selectedNodeId: null,
    onSelectNode: vi.fn(),
    hoveredNodeId: null,
    onHoverNode: vi.fn(),
    selectedEdge: null,
    onSelectEdge: vi.fn(),
    tracedPath: { found: false, nodeIds: [], edgeIds: [] },
    tracedEdgeSet: new Set<string>(),
    activeNeighborhood: null,
    nodeFlags: {},
    isMeshNodeHighlighted: () => true,
    onOpenLogs: vi.fn(),
    onRequestMaintenance: vi.fn(),
  };
}

function ecoProps(
  extra: Partial<React.ComponentProps<typeof EcosystemServiceSvgCanvas>> = {}
): React.ComponentProps<typeof EcosystemServiceSvgCanvas> {
  return {
    isRenderMeshOnly: false,
    zoomScale: 1,
    activeNodes: ECOSYSTEM_NODES,
    activeEdges: ECOSYSTEM_EDGES,
    healthMap: {},
    selectedNodeId: null,
    onSelectNode: vi.fn(),
    selectedEdge: null,
    onSelectEdge: vi.fn(),
    isNodeHighlighted: () => true,
    onOpenLogs: vi.fn(),
    onRequestMaintenance: vi.fn(),
    ...extra,
  };
}

describe('flowPulseTiming', () => {
  it('staggers duration and begin offset deterministically', () => {
    expect(flowPulseTiming(0)).toEqual({ dur: '3.2s', begin: '0s' });
    expect(flowPulseTiming(1)).toEqual({ dur: '3.8s', begin: '-0.7s' });
    expect(flowPulseTiming(5).begin).toBe('0s');
    expect(flowPulseTiming(0, true).dur).toBe('4.8s');
  });

  it('reports reduced-motion only when matchMedia is available and matches', () => {
    // jsdom has no matchMedia -> must not throw and must report false.
    expect(prefersReducedFlowMotion()).toBe(false);
  });
});

describe('PlanetaryMeshSvgCanvas flow pulses', () => {
  it('renders a traveling pulse on healthy edges when flow is enabled', () => {
    render(<PlanetaryMeshSvgCanvas {...planetaryProps()} flowEnabled />);
    expect(screen.getByTestId('flow-pulse-e1')).toBeTruthy();
    expect(screen.getAllByTestId(/^flow-pulse-/).length).toBeGreaterThan(0);
  });

  it('renders no pulses when flow is disabled', () => {
    render(<PlanetaryMeshSvgCanvas {...planetaryProps()} flowEnabled={false} />);
    expect(screen.queryAllByTestId(/^flow-pulse-/)).toHaveLength(0);
  });

  it('suppresses pulses on edges touching an offline node', () => {
    render(
      <PlanetaryMeshSvgCanvas
        {...planetaryProps({ 'prov-render': { status: 'offline' } })}
        flowEnabled
      />
    );
    // e5: tower-mcp -> prov-render (offline target) must not show a moving pulse.
    expect(screen.queryByTestId('flow-pulse-e5')).toBeNull();
    expect(screen.getByTestId('flow-pulse-e1')).toBeTruthy();
  });

  it('flashes node ring when probe latency/status changes (tile-blink)', () => {
    const first = planetaryProps();
    const { rerender } = render(<PlanetaryMeshSvgCanvas {...first} flowEnabled />);
    expect(screen.queryByTestId('mesh-flash-svc-api')).toBeNull();

    // Latency spike 40ms -> 140ms on svc-api between probes.
    const second = planetaryProps({ 'svc-api': { latencyMs: 140 } });
    rerender(<PlanetaryMeshSvgCanvas {...second} flowEnabled />);
    expect(screen.getByTestId('mesh-flash-svc-api')).toBeTruthy();
  });
});

describe('EcosystemServiceSvgCanvas flow pulses + hover trace', () => {
  it('renders one pulse per healthy edge by default', () => {
    render(<EcosystemServiceSvgCanvas {...ecoProps()} />);
    expect(screen.getAllByTestId(/^eco-flow-pulse-/)).toHaveLength(ECOSYSTEM_EDGES.length);
  });

  it('renders no pulses when flow is disabled', () => {
    render(<EcosystemServiceSvgCanvas {...ecoProps({ flowEnabled: false })} />);
    expect(screen.queryAllByTestId(/^eco-flow-pulse-/)).toHaveLength(0);
  });

  it('suppresses the pulse on a broken (error) edge', () => {
    const [src, tgt] = ECOSYSTEM_EDGES[0];
    const healthMap: Record<string, NodeHealth> = {
      [src]: { id: src, name: src, status: 'error', message: 'down', lastChecked: 0 },
    };
    render(<EcosystemServiceSvgCanvas {...ecoProps({ healthMap })} />);
    expect(screen.queryByTestId(`eco-flow-pulse-${src}-${tgt}`)).toBeNull();
    expect(screen.getAllByTestId(/^eco-flow-pulse-/)).toHaveLength(ECOSYSTEM_EDGES.length - 1);
  });

  it('dims edges outside the hovered node neighborhood only', () => {
    render(<EcosystemServiceSvgCanvas {...ecoProps({ hoveredNodeId: ECOSYSTEM_EDGES[0][0] })} />);
    const [src, tgt] = ECOSYSTEM_EDGES[0];
    // Connected edge stays fully visible; an unrelated edge is dimmed to 0.15.
    expect(screen.getByTestId(`eco-edge-${src}-${tgt}`).getAttribute('opacity')).toBe('1');
    const unrelated = ECOSYSTEM_EDGES.find(
      ([s, t]) => s !== src && t !== src && s !== tgt && t !== tgt
    );
    expect(unrelated).toBeTruthy();
    const [us, ut] = unrelated as [string, string];
    expect(screen.getByTestId(`eco-edge-${us}-${ut}`).getAttribute('opacity')).toBe('0.15');
    // Dimmed edge carries no pulse either.
    expect(screen.queryByTestId(`eco-flow-pulse-${us}-${ut}`)).toBeNull();
  });

  it('reports hover changes from node mouse-over', () => {
    const onHoverNode = vi.fn();
    render(<EcosystemServiceSvgCanvas {...ecoProps({ onHoverNode })} />);
    fireEvent.mouseOver(screen.getByTestId('eco-node-eco-studio'));
    expect(onHoverNode).toHaveBeenCalledWith('eco-studio');
  });
});
