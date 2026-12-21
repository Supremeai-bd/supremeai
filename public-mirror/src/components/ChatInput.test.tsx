import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { ChatInput } from './ChatInput';
import type { ModelDetail } from '../types';

vi.mock('../utils/i18n', async () => {
  const { EN_DICT } = await import('../locales/en');
  return { useI18n: () => ({ t: EN_DICT, lang: 'en' }) };
});

describe('ChatInput progressive disclosure', () => {
  afterEach(cleanup);

  it('keeps upload immediate and advanced controls available without changing their state', () => {
    render(
      <ChatInput
        onSendMessage={vi.fn()}
        onStopStreaming={vi.fn()}
        isStreaming={false}
        activeModel={{ name: 'Auto' } as ModelDetail}
        onSelectModel={vi.fn()}
      />
    );
    fireEvent.click(
      screen.getByRole('button', { name: 'Attach files, prompt recipes, and starters' })
    );
    expect(screen.getByText('Upload Image / Document')).toBeVisible();
    const advanced = screen.getByText('More options').closest('details');
    expect(advanced).not.toHaveAttribute('open');
    expect(screen.getByTestId('toggle-deep-research')).not.toBeVisible();
    fireEvent.click(screen.getByText('More options'));
    expect(advanced).toHaveAttribute('open');
    expect(screen.getByTestId('toggle-deep-research')).toBeVisible();
    fireEvent.click(screen.getByTestId('toggle-deep-research'));
    expect(screen.getByText('Deep Research On')).toBeVisible();
  });
});

describe('ChatInput + menu create image/video (#2580 D)', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    window.sessionStorage.clear();
  });

  const renderInput = (extra: object = {}) =>
    render(
      <ChatInput
        onSendMessage={vi.fn()}
        onStopStreaming={vi.fn()}
        isStreaming={false}
        activeModel={{ name: 'Auto' } as ModelDetail}
        onSelectModel={vi.fn()}
        {...extra}
      />
    );

  const openMenu = () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Attach files, prompt recipes, and starters' })
    );

  it('offers create image and create video as top-level + menu items', () => {
    renderInput();
    openMenu();
    expect(screen.getByTestId('menu-generate-image')).toBeVisible();
    expect(screen.getByTestId('menu-generate-video')).toBeVisible();
    expect(screen.getByText('Create image')).toBeVisible();
    expect(screen.getByText('Create video')).toBeVisible();
  });

  it('deep-links to Video Studio with the current input text as prefill', () => {
    const onOpenVideoStudio = vi.fn();
    renderInput({ onOpenVideoStudio });
    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, { target: { value: 'a neon city at night' } });
    openMenu();
    fireEvent.click(screen.getByTestId('menu-generate-video'));
    expect(onOpenVideoStudio).toHaveBeenCalledWith('a neon city at night');
    expect(screen.queryByTestId('menu-generate-video')).toBeNull();
  });

  it('generates an image and shows preview + download', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ data: [{ b64_json: 'QUFBQQ==' }] }),
    });
    vi.stubGlobal('fetch', fetchMock);
    renderInput();
    openMenu();
    fireEvent.click(screen.getByTestId('menu-generate-image'));
    fireEvent.change(screen.getByTestId('image-gen-prompt'), {
      target: { value: 'a blue horse' },
    });
    fireEvent.click(screen.getByTestId('image-gen-submit'));
    const result = await screen.findByTestId('image-gen-result');
    expect(result).toBeVisible();
    expect(screen.getByRole('img')).toHaveAttribute('src', 'data:image/png;base64,QUFBQQ==');
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('images/generations'),
      expect.anything()
    );
    expect(screen.getByRole('link', { name: 'Download' })).toBeVisible();
  });

  it('surfaces the server failure honestly (no fake success)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        json: async () => ({
          error: { message: 'image generation is currently unavailable (see server logs)' },
        }),
      })
    );
    renderInput();
    openMenu();
    fireEvent.click(screen.getByTestId('menu-generate-image'));
    fireEvent.change(screen.getByTestId('image-gen-prompt'), { target: { value: 'x' } });
    fireEvent.click(screen.getByTestId('image-gen-submit'));
    const err = await screen.findByTestId('image-gen-error');
    expect(err).toHaveTextContent('image generation is currently unavailable');
    expect(screen.queryByTestId('image-gen-result')).toBeNull();
  });
});
