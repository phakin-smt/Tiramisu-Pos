import { apiRequest, postJson } from './client';
import type { Promotion, PromotionPayload, PromotionsResponse } from '../types/promotions';

export function getPromotions(signal?: AbortSignal): Promise<PromotionsResponse> {
  return apiRequest('/api/promotions', { signal, cache: 'no-store' });
}

export function createPromotion(payload: PromotionPayload): Promise<Promotion> {
  return postJson('/api/promotions', payload);
}

export function updatePromotion(id: number, payload: PromotionPayload): Promise<Promotion> {
  return apiRequest(`/api/promotions/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function setPromotionActive(id: number, active: boolean): Promise<Promotion> {
  return apiRequest(`/api/promotions/${id}/active`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ active }),
  });
}

export function deletePromotion(id: number): Promise<{ id: number; deleted: boolean }> {
  return apiRequest(`/api/promotions/${id}`, { method: 'DELETE' });
}
