import { remainingStock } from '../../domain/cart';
import { productOffer } from '../../domain/productOffer';
import type { CartItem } from '../../types/domain';
import type { CatalogProduct } from '../../types/products';
import type { PromotionRule } from '../../types/promotions';
import { ProductCard } from './ProductCard';

interface ProductGridProps {
  products: readonly CatalogProduct[];
  cart: readonly CartItem[];
  photos?: ReadonlyMap<number, string>;
  promotions: readonly PromotionRule[];
  onAdd(product: CatalogProduct): void;
}

export function ProductGrid({ products, cart, photos, promotions, onAdd }: ProductGridProps) {
  if (!products.length) return <div className="empty-state">ไม่มีสินค้าในหมวดหมู่นี้</div>;
  return <div className="sell-product-grid">
    {products.map((product) => <ProductCard key={product.id} product={product} remaining={remainingStock(product, cart)} photoUrl={photos?.get(product.id)} offer={productOffer(product, promotions)} onAdd={onAdd} />)}
  </div>;
}
