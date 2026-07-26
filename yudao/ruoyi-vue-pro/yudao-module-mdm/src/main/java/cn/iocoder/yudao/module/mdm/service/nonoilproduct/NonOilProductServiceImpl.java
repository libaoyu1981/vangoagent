package cn.iocoder.yudao.module.mdm.service.nonoilproduct;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductSaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.nonoilproduct.NonOilProductConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.nonoilproduct.NonOilProductDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.nonoilproduct.NonOilProductMapper;
import jakarta.annotation.Resource;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.validation.annotation.Validated;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static cn.iocoder.yudao.framework.common.exception.util.ServiceExceptionUtil.exception;
import static cn.iocoder.yudao.module.mdm.enums.ErrorCodeConstants.*;

@Service
@Validated
public class NonOilProductServiceImpl implements NonOilProductService {

    @Resource
    private NonOilProductMapper nonOilProductMapper;

    @Override
    public Long createNonOilProduct(NonOilProductSaveReqVO createReqVO) {
        validateBarcodeUnique(null, createReqVO.getBarcode());
        NonOilProductDO nonOilProduct = NonOilProductConvert.INSTANCE.convert(createReqVO);
        nonOilProductMapper.insert(nonOilProduct);
        return nonOilProduct.getId();
    }

    @Override
    public void updateNonOilProduct(NonOilProductSaveReqVO updateReqVO) {
        validateExists(updateReqVO.getId());
        validateBarcodeUnique(updateReqVO.getId(), updateReqVO.getBarcode());
        NonOilProductDO updateObj = NonOilProductConvert.INSTANCE.convert(updateReqVO);
        nonOilProductMapper.updateById(updateObj);
    }

    @Override
    public void deleteNonOilProduct(Long id) {
        validateExists(id);
        nonOilProductMapper.deleteById(id);
    }

    @Override
    public void deleteNonOilProductList(List<Long> ids) {
        nonOilProductMapper.deleteBatchIds(ids);
    }

    @Override
    public NonOilProductDO getNonOilProduct(Long id) {
        return nonOilProductMapper.selectById(id);
    }

    @Override
    public PageResult<NonOilProductDO> getNonOilProductPage(NonOilProductPageReqVO pageReqVO) {
        return nonOilProductMapper.selectPage(pageReqVO);
    }

    @Override
    public List<NonOilProductDO> getNonOilProductSimpleList() {
        return nonOilProductMapper.selectList();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public NonOilProductImportRespVO importNonOilProductList(List<NonOilProductImportExcelVO> importList, boolean updateSupport) {
        if (CollUtil.isEmpty(importList)) {
            throw exception(NON_OIL_PRODUCT_IMPORT_LIST_IS_EMPTY);
        }

        NonOilProductImportRespVO respVO = NonOilProductImportRespVO.builder()
                .createBarcodes(new ArrayList<>())
                .updateBarcodes(new ArrayList<>())
                .failureBarcodes(new LinkedHashMap<>())
                .build();
        AtomicInteger index = new AtomicInteger(1);
        importList.forEach(importNonOilProduct -> {
            int currentIndex = index.getAndIncrement();
            if (StrUtil.isBlank(importNonOilProduct.getBarcode())) {
                respVO.getFailureBarcodes().put("第 " + currentIndex + " 行", "商品条码不能为空");
                return;
            }

            NonOilProductDO existNonOilProduct = nonOilProductMapper.selectByBarcode(importNonOilProduct.getBarcode());
            if (existNonOilProduct == null) {
                NonOilProductDO nonOilProduct = BeanUtils.toBean(importNonOilProduct, NonOilProductDO.class);
                nonOilProductMapper.insert(nonOilProduct);
                respVO.getCreateBarcodes().add(importNonOilProduct.getBarcode());
                return;
            }
            if (!updateSupport) {
                respVO.getFailureBarcodes().put(importNonOilProduct.getBarcode(), "商品条码已存在");
                return;
            }
            NonOilProductDO updateNonOilProduct = BeanUtils.toBean(importNonOilProduct, NonOilProductDO.class);
            updateNonOilProduct.setId(existNonOilProduct.getId());
            nonOilProductMapper.updateById(updateNonOilProduct);
            respVO.getUpdateBarcodes().add(importNonOilProduct.getBarcode());
        });
        return respVO;
    }

    private void validateExists(Long id) {
        if (nonOilProductMapper.selectById(id) == null) {
            throw exception(NON_OIL_PRODUCT_NOT_EXISTS);
        }
    }

    private void validateBarcodeUnique(Long id, String barcode) {
        NonOilProductDO existing = nonOilProductMapper.selectByBarcode(barcode);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(NON_OIL_PRODUCT_BARCODE_DUPLICATE, barcode);
        }
    }

}
