from django.urls import path

from products import views, views_sort

app_name = "products"

urlpatterns = [
    path("", views.ProductListView.as_view(), name="list"),
    path("nieuw/", views.ProductCreateView.as_view(), name="create"),
    path("<int:pk>/bewerken/", views.ProductUpdateView.as_view(), name="edit"),
    # ── Category CRUD API ─────────────────────────────────────
    path("api/categories/", views.category_list_api, name="category-list"),
    path("api/categories/create/", views.category_create_api, name="category-create"),
    path("api/categories/<int:pk>/", views.category_update_api, name="category-update"),
    path("api/categories/<int:pk>/delete/", views.category_delete_api, name="category-delete"),
    path("api/categories/reorder/", views_sort.category_reorder_api, name="category-reorder"),
    # ── Producten sorteren binnen categorie ───────────────────
    path(
        "api/categories/<int:category_id>/products/",
        views_sort.category_products_api,
        name="category-products",
    ),
    path(
        "api/categories/<int:category_id>/products/reorder/",
        views_sort.category_products_reorder_api,
        name="category-products-reorder",
    ),
    # ── Alle producten sorteren (Alles-pagina / webshop_order) ─
    path(
        "api/products/webshop-order/",
        views_sort.products_webshop_order_api,
        name="products-webshop-order",
    ),
    path(
        "api/products/webshop-order/reorder/",
        views_sort.products_webshop_order_reorder_api,
        name="products-webshop-order-reorder",
    ),
]
