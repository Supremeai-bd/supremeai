// বাংলা (Phase 0 — App.tsx লাইন-বাজেট headroom): Jarvis toggle-handler আর
// Ctrl+Alt+J shortcut-effect App.tsx থেকে এখানে সরানো হয়েছে। আচরণ হুবহু একই —
// শুধু নির্ভরতাগুলো (state/refs/service) deps হিসেবে পাস করা হয়।
import { useEffect, useRef, type Dispatch, type SetStateAction } from 'react';
import { isJarvisModeEnabled, jarvisService } from '../services/jarvisService';
import { computeJarvisToggleState } from '../utils/jarvisVoiceRouter';

interface JarvisToggleControllerDeps {
  jarvisEnabled: boolean;
  isLiveVoiceOpen: boolean;
  liveVoice: { disconnect: () => void };
  setJarvisEnabled: Dispatch<SetStateAction<boolean>>;
  setIsLiveVoiceOpen: Dispatch<SetStateAction<boolean>>;
}

export function useJarvisToggleController({
  jarvisEnabled,
  isLiveVoiceOpen,
  liveVoice,
  setJarvisEnabled,
  setIsLiveVoiceOpen,
}: JarvisToggleControllerDeps) {
  const handleToggleJarvis = (forceNext?: boolean) => {
    const transition =
      typeof forceNext === 'boolean'
        ? {
            nextJarvisEnabled: forceNext,
            nextLiveVoiceOpen: forceNext,
            action: (forceNext ? 'enable' : 'disable') as 'enable' | 'disable',
          }
        : computeJarvisToggleState(isJarvisModeEnabled() || jarvisEnabled, isLiveVoiceOpen);

    if (transition.action === 'disable') {
      jarvisService.setEnabled(false, { announce: false });
      liveVoice.disconnect();
      setIsLiveVoiceOpen(false);
      setJarvisEnabled(false);
      return;
    }

    jarvisService.setEnabled(true, { announce: false });
    setJarvisEnabled(true);
    setIsLiveVoiceOpen(true);
  };

  const toggleJarvisRef = useRef<() => void>(() => {});
  toggleJarvisRef.current = () => handleToggleJarvis();

  useEffect(() => {
    const onJarvisShortcut = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.altKey && (e.key === 'j' || e.key === 'J')) {
        e.preventDefault();
        toggleJarvisRef.current();
      }
    };
    window.addEventListener('keydown', onJarvisShortcut);
    return () => window.removeEventListener('keydown', onJarvisShortcut);
  }, []);

  return handleToggleJarvis;
}
