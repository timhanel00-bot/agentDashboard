/**
 * What GPU access does, per ticked vendor, under every GPU choice (new machine, new environment,
 * environment settings): it passes devices into the container and installs nothing.
 */
import { IMAGES } from './images';

export const GPU_VENDORS = ['nvidia', 'amd', 'intel'] as const;

const WHAT: Record<string, { name: string; passes: string; software: string }> = {
  nvidia: {
    name: 'NVIDIA',
    passes:
      'passes all NVIDIA GPUs into the container (--gpus all); the NVIDIA runtime also brings the driver libraries and nvidia-smi.',
    software: 'the CUDA toolkit (compiler, headers)',
  },
  amd: { name: 'AMD', passes: 'passes only the devices /dev/kfd and /dev/dri.', software: 'ROCm/HIP' },
  intel: {
    name: 'Intel',
    passes: 'passes only the device /dev/dri.',
    software: 'the Intel compute runtime (Level Zero, OpenCL) and oneAPI',
  },
};

/** The software a ticked vendor still needs when `image` is a preset that does not bring it. */
export function missingSoftware(image: string, gpus: readonly string[]): string[] {
  const preset = IMAGES.find((i) => i.value && i.value === image);
  if (!preset) return [];
  return gpus.filter((g) => WHAT[g] && g !== preset.gpu).map((g) => `${WHAT[g].software} for ${WHAT[g].name}`);
}

export function GpuNote({ gpus, image }: { gpus: readonly string[]; image: string }) {
  const ticked = GPU_VENDORS.filter((g) => gpus.includes(g));
  const missing = missingSoftware(image, ticked);
  const preset = IMAGES.find((i) => i.value && i.value === image);
  return (
    <div className="ad-gpu-note">
      {ticked.map((g) => (
        <div key={g} className="ad-gpu-note__row">
          <strong>{WHAT[g].name}:</strong> {WHAT[g].passes}{' '}
          {g === 'nvidia' ? 'The CUDA toolkit (compiler, headers) must come from the image.' : `${WHAT[g].software} must come from the image or be installed in the container.`}
        </div>
      ))}
      <div className="ad-gpu-note__row">A device the host does not have is skipped; GPU access installs nothing.</div>
      {missing.length > 0 && preset && (
        <div className="ad-gpu-note__hint">
          The {preset.label} image does not bring {missing.join(', nor ')}: install {missing.length > 1 ? 'them' : 'it'} in the container.
        </div>
      )}
    </div>
  );
}
