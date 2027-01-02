import React, { useEffect, useRef } from 'react';
import * as THREE from 'three';
import { isChunkVisible } from '../engine/simulator';
import type { ComponentId, IdentityContext, KBDocument } from '../types/rag';

interface PipelineScene3DProps {
  mode: 'architecture' | 'vectors';
  selectedComponent: ComponentId;
  onSelectComponent: (id: ComponentId) => void;
  simulationPulse: { active: boolean; variant: 'happy' | 'conflict' | 'denied'; key: number };
  docs: KBDocument[];
  identity: IdentityContext;
  reducedMotion: boolean;
  height?: number;
}

interface NodeSpec {
  id: ComponentId;
  label: string;
  sublabel: string;
  pos: [number, number, number];
  color: number;
  hex: string;
  ringColor: number;
}

// Restyled to REF-A/REF-B palette: lime, black, white, light greys only (no red/blue/brown)
const ARCH_NODES: NodeSpec[] = [
  { id: 'A', label: 'A · Intake', sublabel: 'Parse & redact', pos: [-4.2, 1.75, -1.1], color: 0x1c1c1c, hex: '#1C1C1C', ringColor: 0x6b7280 },
  { id: 'B', label: 'B · Index', sublabel: 'ParadeDB · ACL', pos: [-1.05, 0.85, -1.1], color: 0xe5e7eb, hex: '#6B7280', ringColor: 0x9ca3af },
  { id: 'C', label: 'C · Retrieve', sublabel: 'BM25 + Vec RRF', pos: [0.35, -1.05, 1.25], color: 0xb5f23d, hex: '#B5F23D', ringColor: 0x1c1c1c },
  { id: 'D', label: 'D · Assess', sublabel: '8-stage proof', pos: [3.15, -0.35, 0.95], color: 0xffffff, hex: '#111111', ringColor: 0x9ca3af },
  { id: 'E', label: 'E · Verify', sublabel: 'Fail-closed', pos: [2.65, 1.65, -0.35], color: 0xa6e36b, hex: '#A6E36B', ringColor: 0x1c1c1c },
  { id: 'BASE', label: 'rag_base', sublabel: 'BaseHarness', pos: [-3.7, -1.15, 1.2], color: 0x9ca3af, hex: '#6B7280', ringColor: 0xd1d5db },
];

const ARCH_EDGES: Array<{
  from: ComponentId;
  to: ComponentId;
  color: number;
  curveY: number;
  lane: 'offline' | 'online' | 'return';
}> = [
  { from: 'A', to: 'B', color: 0xc4c8cc, curveY: 0.45, lane: 'offline' },
  { from: 'B', to: 'A', color: 0xd8dcde, curveY: -0.5, lane: 'return' },
  { from: 'BASE', to: 'E', color: 0xc4c8cc, curveY: 1.4, lane: 'online' },
  { from: 'E', to: 'C', color: 0xaeb4b8, curveY: -0.52, lane: 'online' },
  { from: 'C', to: 'B', color: 0xbac0c4, curveY: 0.34, lane: 'online' },
  { from: 'B', to: 'C', color: 0xd8dcde, curveY: -0.34, lane: 'return' },
  { from: 'C', to: 'D', color: 0xaeb4b8, curveY: -0.45, lane: 'online' },
  { from: 'D', to: 'E', color: 0xbac0c4, curveY: 0.52, lane: 'online' },
];

function createLabelSprite(title: string, subtitle: string, accentHex: string): THREE.Sprite {
  const canvas = document.createElement('canvas');
  canvas.width = 336;
  canvas.height = 94;
  const ctx = canvas.getContext('2d')!;

  ctx.clearRect(0, 0, canvas.width, canvas.height);

  // Subtle shadow
  ctx.fillStyle = 'rgba(17, 17, 17, 0.06)';
  ctx.beginPath();
  ctx.roundRect(14, 15, 308, 70, 35);
  ctx.fill();

  // White pill card with crisp 1px border
  ctx.fillStyle = 'rgba(255, 255, 255, 0.97)';
  ctx.strokeStyle = 'rgba(17, 17, 17, 0.14)';
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.roundRect(12, 10, 312, 70, 35);
  ctx.fill();
  ctx.stroke();

  // Circular dot accent
  ctx.fillStyle = accentHex;
  ctx.beginPath();
  ctx.arc(40, 45, 7, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = '#111111';
  ctx.font = '600 22px "Poppins", "Inter", sans-serif';
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';
  ctx.fillText(title, 60, 35);

  ctx.fillStyle = '#6B7280';
  ctx.font = '500 14.5px "JetBrains Mono", ui-monospace, monospace';
  ctx.fillText(subtitle, 60, 59);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;

  const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: false });
  const sprite = new THREE.Sprite(mat);
  sprite.scale.set(2.4, 0.67, 1);
  return sprite;
}

export const PipelineScene3D: React.FC<PipelineScene3DProps> = ({
  mode,
  selectedComponent,
  onSelectComponent,
  simulationPulse,
  docs,
  identity,
  reducedMotion,
  height = 440,
}) => {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const selectedRef = useRef<ComponentId>(selectedComponent);
  const modeRef = useRef(mode);
  const reducedRef = useRef(reducedMotion);
  const pulseRef = useRef(simulationPulse);
  const onSelectRef = useRef(onSelectComponent);

  useEffect(() => {
    selectedRef.current = selectedComponent;
  }, [selectedComponent]);
  useEffect(() => {
    modeRef.current = mode;
  }, [mode]);
  useEffect(() => {
    reducedRef.current = reducedMotion;
  }, [reducedMotion]);
  useEffect(() => {
    pulseRef.current = simulationPulse;
  }, [simulationPulse]);
  useEffect(() => {
    onSelectRef.current = onSelectComponent;
  }, [onSelectComponent]);

  useEffect(() => {
    const container = mountRef.current;
    if (!container) return;

    const scene = new THREE.Scene();
    const width = Math.max(container.clientWidth, 280);
    const initialHeight = Math.max(container.clientHeight, height);
    const camera = new THREE.PerspectiveCamera(40, width / initialHeight, 0.1, 100);
    camera.position.set(0.3, 2.8, 10.6);

    const renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      powerPreference: 'high-performance',
    });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, initialHeight);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.02;
    container.appendChild(renderer.domElement);

    // Clean studio neutral lighting
    const hemi = new THREE.HemisphereLight(0xffffff, 0xe5e7eb, 1.45);
    scene.add(hemi);
    const keyLight = new THREE.DirectionalLight(0xffffff, 1.2);
    keyLight.position.set(6, 11, 8);
    scene.add(keyLight);
    const fillLight = new THREE.DirectionalLight(0xf3f4f6, 0.65);
    fillLight.position.set(-7, 4, 5);
    scene.add(fillLight);

    // Minimalist light-grey floor grid
    const grid = new THREE.GridHelper(22, 22, 0xd1d5db, 0xe8eaec);
    grid.position.y = -2.45;
    const gridMats = Array.isArray(grid.material) ? grid.material : [grid.material];
    gridMats.forEach((m) => {
      m.transparent = true;
      m.opacity = 0.65;
    });
    scene.add(grid);

    // Architecture Group
    const archGroup = new THREE.Group();
    scene.add(archGroup);

    const nodeMeshes: Array<{
      id: ComponentId;
      mesh: THREE.Mesh;
      ring: THREE.Mesh;
      baseY: number;
      hitArea: THREE.Mesh;
    }> = [];
    const nodePosMap = new Map<ComponentId, THREE.Vector3>();

    const sphereGeo = new THREE.SphereGeometry(0.52, 28, 28);
    const ringGeo = new THREE.TorusGeometry(0.8, 0.024, 12, 56);
    const hitGeo = new THREE.SphereGeometry(1.0, 12, 12);
    const hitMat = new THREE.MeshBasicMaterial({ visible: false });

    const disposableGeos: THREE.BufferGeometry[] = [sphereGeo, ringGeo, hitGeo];
    const disposableMats: THREE.Material[] = [hitMat];
    const disposableTex: THREE.Texture[] = [];

    for (const spec of ARCH_NODES) {
      const vec = new THREE.Vector3(...spec.pos);
      nodePosMap.set(spec.id, vec);

      const mat = new THREE.MeshStandardMaterial({
        color: spec.color,
        roughness: 0.28,
        metalness: 0.08,
      });
      const mesh = new THREE.Mesh(sphereGeo, mat);
      mesh.position.copy(vec);
      archGroup.add(mesh);

      const rMat = new THREE.MeshBasicMaterial({
        color: spec.ringColor,
        transparent: true,
        opacity: 0.35,
      });
      const ring = new THREE.Mesh(ringGeo, rMat);
      ring.position.copy(vec);
      ring.rotation.x = Math.PI * 0.42;
      archGroup.add(ring);

      const hitArea = new THREE.Mesh(hitGeo, hitMat);
      hitArea.position.copy(vec);
      hitArea.userData = { componentId: spec.id };
      archGroup.add(hitArea);

      const label = createLabelSprite(spec.label, spec.sublabel, spec.hex);
      label.position.set(vec.x, vec.y + 1.05, vec.z);
      archGroup.add(label);
      if (label.material.map) disposableTex.push(label.material.map);
      disposableMats.push(mat, rMat, label.material);

      nodeMeshes.push({ id: spec.id, mesh, ring, baseY: vec.y, hitArea });
    }

    // Thin light-grey connecting curves + subtle beads
    const packetGeo = new THREE.SphereGeometry(0.1, 14, 14);
    disposableGeos.push(packetGeo);

    const edgePackets: Array<{
      curve: THREE.CatmullRomCurve3;
      mesh: THREE.Mesh;
      mat: THREE.MeshBasicMaterial;
      baseColor: number;
      speed: number;
      offset: number;
      lane: string;
    }> = [];

    for (const edge of ARCH_EDGES) {
      const start = nodePosMap.get(edge.from)!;
      const end = nodePosMap.get(edge.to)!;
      const mid = new THREE.Vector3().addVectors(start, end).multiplyScalar(0.5);
      mid.y += edge.curveY;
      mid.z += edge.lane === 'return' ? -0.42 : 0.22;

      const curve = new THREE.CatmullRomCurve3([start.clone(), mid, end.clone()]);
      const tubeGeo = new THREE.TubeGeometry(curve, 38, edge.lane === 'return' ? 0.015 : 0.022, 8, false);
      const tubeMat = new THREE.MeshBasicMaterial({
        color: edge.color,
        transparent: true,
        opacity: edge.lane === 'return' ? 0.45 : 0.72,
      });
      archGroup.add(new THREE.Mesh(tubeGeo, tubeMat));
      disposableGeos.push(tubeGeo);
      disposableMats.push(tubeMat);

      const packetColor = edge.lane === 'online' ? 0x1c1c1c : 0xb5f23d;
      const pMat = new THREE.MeshBasicMaterial({ color: packetColor });
      const pMesh = new THREE.Mesh(packetGeo, pMat);
      archGroup.add(pMesh);
      disposableMats.push(pMat);
      edgePackets.push({
        curve,
        mesh: pMesh,
        mat: pMat,
        baseColor: packetColor,
        speed: edge.lane === 'return' ? 0.18 : 0.28,
        offset: Math.random(),
        lane: edge.lane,
      });
    }

    // Subtle grey dust specks
    const speckCount = 120;
    const speckPos = new Float32Array(speckCount * 3);
    for (let i = 0; i < speckCount; i++) {
      speckPos[i * 3] = (Math.random() - 0.5) * 22;
      speckPos[i * 3 + 1] = (Math.random() - 0.5) * 11;
      speckPos[i * 3 + 2] = (Math.random() - 0.5) * 16 - 2;
    }
    const speckGeo = new THREE.BufferGeometry();
    speckGeo.setAttribute('position', new THREE.BufferAttribute(speckPos, 3));
    const speckMat = new THREE.PointsMaterial({ color: 0xcbd5e1, size: 0.045, transparent: true, opacity: 0.5 });
    const specks = new THREE.Points(speckGeo, speckMat);
    scene.add(specks);
    disposableGeos.push(speckGeo);
    disposableMats.push(speckMat);

    // Vector Space Group (palette: lime, black, dimmed light grey)
    const vectorGroup = new THREE.Group();
    scene.add(vectorGroup);

    const allChunks = docs.flatMap((d) => d.chunks);
    const pointGeo = new THREE.SphereGeometry(0.18, 16, 16);
    const haloGeo = new THREE.SphereGeometry(0.32, 12, 12);
    disposableGeos.push(pointGeo, haloGeo);

    const bgCount = 140;
    const bgPos = new Float32Array(bgCount * 3);
    const centers = [
      [-1.3, 0.8, 1.1],
      [1.4, -0.6, 0.8],
      [0.4, -1.2, -1.3],
      [1.3, 1.1, -0.9],
    ];
    for (let i = 0; i < bgCount; i++) {
      const c = centers[i % centers.length];
      bgPos[i * 3] = c[0] + (Math.random() - 0.5) * 2.1;
      bgPos[i * 3 + 1] = c[1] + (Math.random() - 0.5) * 1.6;
      bgPos[i * 3 + 2] = c[2] + (Math.random() - 0.5) * 2.1;
    }
    const bgGeo = new THREE.BufferGeometry();
    bgGeo.setAttribute('position', new THREE.BufferAttribute(bgPos, 3));
    const bgMat = new THREE.PointsMaterial({ size: 0.068, color: 0xd1d5db, transparent: true, opacity: 0.65 });
    vectorGroup.add(new THREE.Points(bgGeo, bgMat));
    disposableGeos.push(bgGeo);
    disposableMats.push(bgMat);

    for (const chunk of allChunks) {
      const visible = isChunkVisible(chunk, identity);
      const color = visible
        ? chunk.trust_level === 'approved'
          ? 0xb5f23d
          : 0x1c1c1c
        : 0xd1d5db;
      const pMat = new THREE.MeshStandardMaterial({
        color,
        roughness: 0.3,
        metalness: 0.08,
        transparent: !visible,
        opacity: visible ? 1 : 0.42,
      });
      const sphere = new THREE.Mesh(pointGeo, pMat);
      sphere.position.set(chunk.vector_3d[0] * 1.85, chunk.vector_3d[1] * 1.45, chunk.vector_3d[2] * 1.65);
      vectorGroup.add(sphere);
      disposableMats.push(pMat);

      if (visible) {
        const hMat = new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.14 });
        const halo = new THREE.Mesh(haloGeo, hMat);
        halo.position.copy(sphere.position);
        vectorGroup.add(halo);
        disposableMats.push(hMat);
      }

      const tag = createLabelSprite(
        chunk.chunk_id,
        visible ? `ALLOWED · ${chunk.trust_level}` : `DENIED (${chunk.tenant_id})`,
        visible ? '#B5F23D' : '#9CA3AF'
      );
      tag.position.set(sphere.position.x, sphere.position.y + 0.5, sphere.position.z);
      tag.scale.set(1.58, 0.46, 1);
      vectorGroup.add(tag);
      if (tag.material.map) disposableTex.push(tag.material.map);
      disposableMats.push(tag.material);
    }

    // Smooth pointer orbit controls
    let targetYaw = 0.08;
    let currentYaw = 0.08;
    let targetPitch = 0.24;
    let currentPitch = 0.24;
    let radius = 10.6;
    let isDragging = false;
    let lastX = 0;
    let lastY = 0;
    let movedDist = 0;

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();

    const onPointerDown = (e: PointerEvent) => {
      isDragging = true;
      movedDist = 0;
      lastX = e.clientX;
      lastY = e.clientY;
    };

    const onPointerMove = (e: PointerEvent) => {
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;

      if (isDragging) {
        const dx = e.clientX - lastX;
        const dy = e.clientY - lastY;
        movedDist += Math.hypot(dx, dy);
        targetYaw -= dx * 0.0055;
        targetPitch = Math.max(-0.32, Math.min(0.82, targetPitch + dy * 0.0045));
        lastX = e.clientX;
        lastY = e.clientY;
        renderer.domElement.style.cursor = 'grabbing';
        return;
      }

      if (modeRef.current === 'architecture') {
        raycaster.setFromCamera(pointer, camera);
        const hits = raycaster.intersectObjects(nodeMeshes.map((n) => n.hitArea));
        renderer.domElement.style.cursor = hits.length > 0 ? 'pointer' : 'grab';
      } else {
        renderer.domElement.style.cursor = 'grab';
      }
    };

    const onPointerUp = () => {
      isDragging = false;
      renderer.domElement.style.cursor = 'grab';
      if (movedDist < 6 && modeRef.current === 'architecture') {
        raycaster.setFromCamera(pointer, camera);
        const hits = raycaster.intersectObjects(nodeMeshes.map((n) => n.hitArea));
        if (hits.length > 0) {
          const cid = hits[0].object.userData.componentId as ComponentId;
          onSelectRef.current(cid);
        }
      }
    };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      radius = Math.max(7.0, Math.min(15.5, radius + e.deltaY * 0.005));
    };

    renderer.domElement.style.cursor = 'grab';
    renderer.domElement.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);
    renderer.domElement.addEventListener('wheel', onWheel, { passive: false });

    const resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.max(entry.contentRect.width, 280);
        const h = Math.max(entry.contentRect.height, height);
        camera.aspect = w / h;
        camera.updateProjectionMatrix();
        renderer.setSize(w, h);
      }
    });
    resizeObserver.observe(container);

    let rafId = 0;
    let paused = false;
    const onVisibility = () => {
      paused = document.hidden;
    };
    document.addEventListener('visibilitychange', onVisibility);

    const clock = new THREE.Clock();

    const animate = () => {
      rafId = requestAnimationFrame(animate);
      if (paused) return;

      const t = clock.getElapsedTime();
      const showArch = modeRef.current === 'architecture';
      archGroup.visible = showArch;
      vectorGroup.visible = !showArch;

      if (!isDragging && !reducedRef.current) {
        targetYaw += showArch ? 0.0008 : 0.0016;
      }

      currentYaw += (targetYaw - currentYaw) * 0.08;
      currentPitch += (targetPitch - currentPitch) * 0.08;

      camera.position.x = Math.sin(currentYaw) * Math.cos(currentPitch) * radius;
      camera.position.y = Math.sin(currentPitch) * radius + 0.3;
      camera.position.z = Math.cos(currentYaw) * Math.cos(currentPitch) * radius;
      camera.lookAt(0, 0.05, 0);

      if (showArch) {
        const sel = selectedRef.current;
        const pulse = pulseRef.current;
        for (let i = 0; i < nodeMeshes.length; i++) {
          const n = nodeMeshes[i];
          const isSel = n.id === sel;
          const bob = reducedRef.current ? 0 : Math.sin(t * 1.25 + i * 0.85) * 0.065;
          n.mesh.position.y = n.baseY + bob;
          n.ring.position.y = n.baseY + bob;
          n.hitArea.position.y = n.baseY + bob;
          if (!reducedRef.current) {
            n.mesh.rotation.y = t * 0.3 + i;
            n.ring.rotation.z = t * (isSel ? 0.75 : 0.22);
          }
          const scale = isSel ? 1.22 + (reducedRef.current ? 0 : Math.sin(t * 3.2) * 0.04) : 1.0;
          n.mesh.scale.setScalar(scale);
          const rm = n.ring.material as THREE.MeshBasicMaterial;
          rm.opacity = isSel ? 0.85 : 0.28;
        }

        const speedMult = pulse.active && !reducedRef.current ? 2.2 : 1.0;
        const overrideColor =
          pulse.active && pulse.variant === 'denied'
            ? 0x1c1c1c
            : pulse.active && pulse.variant === 'conflict'
            ? 0x6b7280
            : pulse.active && pulse.variant === 'happy'
            ? 0xb5f23d
            : null;
        for (const p of edgePackets) {
          const u = reducedRef.current ? p.offset : (t * p.speed * speedMult + p.offset) % 1;
          p.curve.getPointAt(u, p.mesh.position);
          p.mat.color.setHex(overrideColor && p.lane === 'online' ? overrideColor : p.baseColor);
        }
      }

      if (!reducedRef.current) {
        specks.rotation.y = t * 0.008;
      }

      renderer.render(scene, camera);
    };

    animate();

    return () => {
      cancelAnimationFrame(rafId);
      resizeObserver.disconnect();
      document.removeEventListener('visibilitychange', onVisibility);
      renderer.domElement.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', onPointerUp);
      renderer.domElement.removeEventListener('wheel', onWheel);
      grid.geometry.dispose();
      gridMats.forEach((m) => m.dispose());
      disposableGeos.forEach((g) => g.dispose());
      disposableMats.forEach((m) => m.dispose());
      disposableTex.forEach((tx) => tx.dispose());
      renderer.dispose();
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement);
      }
    };
  }, [docs, identity, height]);

  return (
    <div
      ref={mountRef}
      style={{ width: '100%', height: '100%', minHeight: height, flex: 1, display: 'block' }}
      aria-label="Interactive Three.js 3D Grounded RAG Harness topology"
    />
  );
};
