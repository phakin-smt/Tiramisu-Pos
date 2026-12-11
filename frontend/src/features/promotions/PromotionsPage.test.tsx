import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Promotion } from '../../types/promotions';
import { StoreProvider } from '../stores/StoreContext';
import { PromotionsPage } from './PromotionsPage';

const menu = (productId: number, name: string, stockNow: number, active = true) => ({
  productId, code: `M${productId}`, name, category: 'Tiramisu', icon: '', imageUrl: null, active, price: 69, cost: 30, minStock: 1,
  stockNow, prepared: 10, sold: 2, giveaway: 0, waste: 0, sellThrough: 0.2,
});
const menus = [menu(1, 'Few', 2), menu(2, 'Plenty', 12), menu(3, 'Retired', 0, false)];
const saved: Promotion = {
  id: 5, name: 'ระบายเย็น', kind: 'price', productIds: [2], quantity: 1, price: 49, oneDay: true, activeOn: null,
  startTime: null, endTime: null, active: false, soldQty: 3, discountTotal: 60,
};

function json(body: unknown, status = 200): Response {
  return { ok: status < 400, status, headers: new Headers({ 'content-type': 'application/json' }), json: async () => body } as Response;
}

function mockServer(promotions: Promotion[], change?: (url: string, init: RequestInit) => Response) {
  const fetchMock = vi.fn((input: string | URL | Request, init: RequestInit = {}) => {
    const url = String(input);
    if (url === '/api/stores') return Promise.resolve(json({ stores: [{ id: 1, code: 'a', name: 'A', logoUrl: null }], storeId: 1 }));
    if (url === '/api/pricing-rules') return Promise.resolve(json({ storeId: 1, bundle: { unitPrice: 69, quantity: 3, price: 200 }, wholesale: null }));
    if (url === '/api/offline-payment-config') return Promise.resolve(json({ configured: false }));
    if (url.startsWith('/api/stock/daily-summary')) return Promise.resolve(json({ date: '2026-12-11', items: menus }));
    if (url === '/api/promotions' && !init.method) return Promise.resolve(json({ storeId: 1, promotions }));
    if (change) return Promise.resolve(change(url, init));
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

const renderPage = () => render(<StoreProvider><PromotionsPage /></StoreProvider>);
async function openForm() {
  const button = await screen.findByRole('button', { name: /สร้างโปรใหม่/ });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  return screen.getByRole('dialog', { name: 'สร้างโปรใหม่' });
}

describe('PromotionsPage', () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

  it('shows what each promotion does and what it has sold', async () => {
    mockServer([saved]); renderPage();
    const item = await screen.findByRole('article', { name: 'ระบายเย็น' });
    expect(item).toHaveTextContent('ปิดอยู่');
    expect(item).toHaveTextContent('ขายไปแล้ว 3 ชิ้น · ลดรวม ฿60.00');
    await waitFor(() => expect(item).toHaveTextContent('ลดเหลือชิ้นละ ฿49.00 · Plenty'));
  });

  it('offers the menus with most left first, and not ones off sale with none left', async () => {
    mockServer([]); renderPage();
    const form = await openForm();
    expect(within(form).getAllByRole('checkbox').map((box) => box.closest('label')?.querySelector('strong')?.textContent)).toEqual(['Plenty', 'Few']);
  });

  it('creates a promotion and switches it on', async () => {
    const fetchMock = mockServer([], (_url, init) => json({ ...saved, ...JSON.parse(String(init.body)), id: 9, soldQty: 0, active: true, oneDay: false }));
    renderPage();
    const form = await openForm();
    fireEvent.click(within(form).getByRole('checkbox', { name: /Plenty/ }));
    fireEvent.change(within(form).getByLabelText('ลดเหลือชิ้นละ (บาท)'), { target: { value: '49' } });
    expect(form).toHaveTextContent('Plenty 1 ชิ้น จาก ฿69.00 เหลือ ฿49.00');
    fireEvent.click(within(form).getByRole('button', { name: 'เปิดใช้โปร' }));
    expect(await screen.findByText('เปิดใช้โปร "ลดเหลือ 49 บาท" แล้ว')).toBeInTheDocument();
    expect(screen.getByRole('article', { name: 'ลดเหลือ 49 บาท' })).toHaveTextContent('กำลังใช้');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const sent = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(String(sent?.[1]?.body))).toEqual({
      name: 'ลดเหลือ 49 บาท', kind: 'price', productIds: [2], quantity: 1, price: 49, oneDay: true, startTime: null, endTime: null, active: true,
    });
  });

  it('warns before selling below cost, without stopping it', async () => {
    mockServer([]); renderPage();
    const form = await openForm();
    fireEvent.click(within(form).getByRole('checkbox', { name: /Plenty/ }));
    fireEvent.change(within(form).getByLabelText('ลดเหลือชิ้นละ (บาท)'), { target: { value: '20' } });
    expect(form).toHaveTextContent('ต่ำกว่าต้นทุน ขายแล้วขาดทุน: Plenty');
    expect(within(form).getByRole('button', { name: 'เปิดใช้โปร' })).toBeEnabled();
  });

  it('says what is missing instead of asking the server', async () => {
    const fetchMock = mockServer([]); renderPage();
    const form = await openForm();
    fireEvent.click(within(form).getByRole('button', { name: 'เปิดใช้โปร' }));
    expect(within(form).getByRole('alert')).toHaveTextContent('เลือกเมนูอย่างน้อย 1 เมนู');
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
  });

  it('keeps the form and what was typed when saving fails', async () => {
    mockServer([], () => json({ error: 'บันทึกไม่ได้' }, 500)); renderPage();
    const form = await openForm();
    fireEvent.click(within(form).getByRole('checkbox', { name: /Plenty/ }));
    fireEvent.change(within(form).getByLabelText('ลดเหลือชิ้นละ (บาท)'), { target: { value: '49' } });
    fireEvent.click(within(form).getByRole('button', { name: 'บันทึกไว้ก่อน' }));
    expect(await within(form).findByText('บันทึกไม่ได้')).toBeInTheDocument();
    expect(within(form).getByLabelText('ลดเหลือชิ้นละ (บาท)')).toHaveValue('49');
  });

  it('switches one on and deletes it', async () => {
    const fetchMock = mockServer([saved], (_url, init) => (init.method === 'DELETE' ? json({ id: 5, deleted: true }) : json({ ...saved, active: true, oneDay: false })));
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'เปิดใช้วันนี้' }));
    expect(await screen.findByText('กำลังใช้')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith('/api/promotions/5/active', expect.objectContaining({ method: 'PATCH', body: '{"active":true}' }));
    fireEvent.click(screen.getByRole('button', { name: 'ลบ' }));
    await waitFor(() => expect(screen.queryByRole('article', { name: 'ระบายเย็น' })).not.toBeInTheDocument());
  });
});
